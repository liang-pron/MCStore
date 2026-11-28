package dev.mcstore.fabric;

import com.mojang.brigadier.arguments.StringArgumentType;
import java.io.IOException;
import java.nio.file.*;
import java.util.*;
import java.util.concurrent.CompletableFuture;
import java.util.function.Consumer;
import net.fabricmc.api.ClientModInitializer;
import net.fabricmc.fabric.api.client.command.v2.*;
import net.fabricmc.fabric.api.event.lifecycle.v1.*;
import net.minecraft.client.Minecraft;
import net.minecraft.client.KeyMapping;
import com.mojang.blaze3d.platform.InputConstants;
import net.fabricmc.fabric.api.client.keymapping.v1.KeyMappingHelper;
import net.minecraft.resources.Identifier;
import net.minecraft.client.gui.screens.Screen;
import net.minecraft.core.BlockPos;
import net.minecraft.network.chat.Component;
import net.minecraft.server.MinecraftServer;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.world.level.Level;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.lwjgl.sdl.*;

/** The client only brokers user choices; world access is dispatched to the server. */
public final class MCStoreClient implements ClientModInitializer {
    private static final Logger LOG = LoggerFactory.getLogger("MCStore");
    public static String message = "选择文件存入，或从列表中取回文件。";
    public static boolean busy;
    public static int completed, total = 1, revision;
    public static List<WorldStore.Entry> entries = List.of();
    public static Path lastExport;
    private static KeyMapping openKey;
    private static Path lastDirectory = Path.of(System.getProperty("user.home"));
    private static long choiceGeneration;
    private static MinecraftServer observedServer;

    @Override public void onInitializeClient() {
        Minecraft minecraft=Minecraft.getInstance();
        try { Preferences.load(minecraft.gameDirectory.toPath()); }
        catch(IOException error) { message="设置读取失败："+failure(error); LOG.warn(message,error); }
        openKey=KeyMappingHelper.registerKeyMapping(new KeyMapping("key.mcstore.open",InputConstants.Type.KEYBOARD,InputConstants.KEY_M,
                KeyMapping.Category.register(Identifier.parse("mcstore:main"))));
        ServerTickEvents.END_SERVER_TICK.register(WorldStore::tick);
        ServerLifecycleEvents.SERVER_STOPPING.register(WorldStore::stop);
        net.fabricmc.fabric.api.client.event.lifecycle.v1.ClientTickEvents.END_CLIENT_TICK.register(client -> {
            while(openKey.consumeClick()) if(client.player!=null&&client.gui.screen()==null) open();
            MinecraftServer current = client.getSingleplayerServer();
            if (current != observedServer) {
                observedServer = current; choiceGeneration++; busy = false;
                entries = List.of(); revision++; completed = 0; total = 1;
                message = "选择文件存入，或刷新文件列表。";
            }
        });
        ClientCommandRegistrationCallback.EVENT.register((dispatcher, context) -> dispatcher.register(
            ClientCommands.literal("mcstore").executes(command -> { open(); return 1; })
                .then(ClientCommands.literal("import").executes(command -> { chooseFile(); return 1; }))
                .then(ClientCommands.literal("list").executes(command -> { open(); return 1; }))
                .then(ClientCommands.literal("cancel").executes(command -> { cancel(); return 1; }))
                .then(ClientCommands.literal("export").then(ClientCommands.argument("id", StringArgumentType.word())
                    .executes(command -> { exportId(StringArgumentType.getString(command, "id")); return 1; })))
        ));
        LOG.info("MCStore Fabric ready: M or /mcstore (Minecraft26.3,1024states,no block entities)");
    }
    public static boolean available() { return Minecraft.getInstance().getSingleplayerServer() != null; }
    public static Path outputDirectory() { return Preferences.output(); }
    public static String openKeyName() { return openKey==null?"M":openKey.getTranslatedKeyMessage().getString(); }
    public static void open() { Minecraft client = Minecraft.getInstance(); client.execute(() -> client.setScreenAndShow(new StoreScreen())); }
    private static void show(String text, boolean error) {
        message = text;
        Minecraft client = Minecraft.getInstance();
        if (client.player != null) client.gui.chatListener().handleSystemMessage(Component.literal("[MCStore] " + text), false);
        if (error) LOG.warn("MCStore: {}", text);
    }
    private static String failure(Throwable error) {
        while (error.getCause() != null && (error instanceof java.util.concurrent.CompletionException || error instanceof java.util.concurrent.ExecutionException)) error = error.getCause();
        return error.getMessage() == null ? error.getClass().getSimpleName() : error.getMessage();
    }
    private static void onServer(ServerAction action) {
        Minecraft client = Minecraft.getInstance(); MinecraftServer server = client.getSingleplayerServer();
        if (server == null || client.player == null) { busy=false; show("当前仅支持单人世界；多人服务器需要服务端配合。", true); return; }
        UUID playerId = client.player.getUUID();
        server.execute(() -> {
            try {
                ServerPlayer player = server.getPlayerList().getPlayer(playerId);
                if (player == null || server.isStopped()) throw new IOException("世界已关闭，请重新进入");
                action.run(server, player);
            } catch (Exception error) { client.execute(() -> {
                if (client.getSingleplayerServer() == server) { busy = false; show(failure(error), true); }
            }); }
        });
    }
    private interface ServerAction { void run(MinecraftServer server, ServerPlayer player) throws Exception; }
    private static Consumer<WorldStore.Update> listener(MinecraftServer server) {
        Minecraft client = Minecraft.getInstance();
        return update -> client.execute(() -> {
            if (client.getSingleplayerServer() != server) return;
            message = update.text(); completed = update.completed(); total = Math.max(1, update.total());
            if(update.output()!=null) lastExport=update.output();
            busy = !update.finished();
            if (update.finished()) { show(update.text(), update.error()); refresh(true); }
        });
    }
    public static void refresh() {
        refresh(false);
    }
    private static void refresh(boolean preserveMessage) {
        if (!available()) { entries = List.of(); revision++; return; }
        onServer((server, player) -> {
            WorldStore.Session session = WorldStore.session(server);
            WorldStore.Discovery discovery = session.discover();
            boolean active = session.busy();
            Minecraft.getInstance().execute(() -> {
                if (Minecraft.getInstance().getSingleplayerServer() != server) return;
                entries = discovery.entries(); revision++;
                if (!preserveMessage && !active && !busy) message = "共 " + entries.size() + " 份记录" + (discovery.unreadable() > 0 ? "；附近有未能读取的旧存储，请靠近后重试。" : "。旧文件可在附近自动发现。");
            });
        });
    }
    public static void chooseFile() {
        if (busy) { show("请先等待或取消当前任务", true); return; }
        if (!available()) { show("请先进入单人主世界", true); return; }
        Minecraft client = Minecraft.getInstance(); MinecraftServer server = client.getSingleplayerServer();
        long generation = ++choiceGeneration;
        busy = true; message = "请选择要存入的文件…";
        try { NativeDialogs.open(false,client.getWindow().handle(),lastDirectory+java.io.File.separator,result->{
            client.execute(() -> {
                if (generation != choiceGeneration || client.getSingleplayerServer() != server) return;
                if (result.error() != null) { busy = false; show("无法打开文件选择器：" + result.error(), true); return; }
                if (result.path() == null) { busy = false; message = "已取消选择"; return; }
                try {
                    Path file=Path.of(result.path()); lastDirectory = file.getParent(); prepareFile(file, server);
                } catch(RuntimeException error) { busy=false; show("文件路径无效："+failure(error),true); }
            });
        }); } catch(RuntimeException error) { busy=false; show("无法打开文件选择器："+failure(error),true); }
    }
    public static void prepareFile(Path file, MinecraftServer expectedServer) {
        long generation = ++choiceGeneration;
        Minecraft client = Minecraft.getInstance(); busy = true; message = "正在压缩并编码文件…";
        CompletableFuture.supplyAsync(() -> {
            try { return Format.encode(file); } catch (IOException error) { throw new java.util.concurrent.CompletionException(error); }
        }, WorldStore.IO).whenComplete((prepared, error) -> client.execute(() -> {
            if (generation != choiceGeneration) return;
            if (error != null) { busy = false; show(failure(error), true); return; }
            if (client.getSingleplayerServer() != expectedServer || client.player == null) { busy = false; show("世界已切换，请重新选择文件", true); return; }
            onServer((server, player) -> {
                if (!player.isCreative()) throw new IOException("存入文件需要创造模式，以免误伤生存世界");
                if (!player.level().dimension().equals(Level.OVERWORLD)) throw new IOException("当前仅支持主世界");
                BlockPos origin = WorldStore.nearbyOrigin(player.blockPosition());
                client.execute(() -> {
                    if (generation != choiceGeneration || client.getSingleplayerServer() != server) return;
                    busy = false; message = "请确认生成范围"; client.setScreenAndShow(new PreviewScreen(prepared, origin, server));
                });
            });
        }));
    }
    public static void startImport(Format.Prepared prepared, BlockPos origin, MinecraftServer expectedServer) {
        if (busy) return;
        busy = true; message = "正在准备生成…";
        onServer((server, player) -> {
            if (server != expectedServer || !player.isCreative() || !player.level().dimension().equals(Level.OVERWORLD))
                throw new IOException("请在原单人主世界的创造模式中生成");
            WorldStore.session(server).startImport(origin, prepared, listener(server));
        });
        Minecraft.getInstance().setScreenAndShow(new StoreScreen());
    }
    public static void export(WorldStore.Entry entry) {
        if (busy) return;
        busy = true; message = "正在准备读取…"; Path output = outputDirectory();
        onServer((server, player) -> WorldStore.session(server).startExport(entry, output, listener(server)));
    }
    private static void exportId(String id) {
        onServer((server, player) -> {
            List<WorldStore.Entry> matches = WorldStore.session(server).discover().entries().stream().filter(entry -> entry.id().equals(id)).toList();
            Minecraft.getInstance().execute(() -> {
                if (Minecraft.getInstance().getSingleplayerServer() != server) return;
                if (matches.size() == 1) export(matches.getFirst());
                else show("找到 " + matches.size() + " 份匹配记录，请在 /mcstore 面板中选择。", true);
            });
        });
    }
    public static void cancel() {
        choiceGeneration++;
        onServer((server, player) -> { WorldStore.session(server).cancel(); Minecraft.getInstance().execute(() -> { busy = false; refresh(true); }); });
    }
    public static void openOutput() {
        try {
            Files.createDirectories(outputDirectory());
            if (!SDLMisc.SDL_OpenURL(outputDirectory().toAbsolutePath().toUri().toString()))
                throw new IOException(SDLError.SDL_GetError());
        } catch (Exception error) { show("无法打开目录：" + outputDirectory() + "；" + failure(error), true); }
    }
    public static void chooseOutput() {
        if(busy) return;
        Minecraft client=Minecraft.getInstance();
        try { NativeDialogs.open(true,client.getWindow().handle(),outputDirectory().toString(),result->{
            client.execute(()->{
                if(result.error()!=null) { show("无法选择目录："+result.error(),true); return; }
                if(result.path()==null) return;
                try { Preferences.setOutput(Path.of(result.path())); revision++; show("取回目录已设为："+outputDirectory(),false); }
                catch(Exception failure) { show("保存目录设置失败："+failure(failure),true); }
            });
        }); } catch(RuntimeException error) { show("无法选择目录："+failure(error),true); }
    }
    public static void defaultOutput() {
        try { Preferences.setOutput(Preferences.defaultOutput()); revision++; show("取回目录："+outputDirectory(),false); }
        catch(IOException error) { show("保存设置失败："+failure(error),true); }
    }
    public static void cycleSpeed() {
        try { Preferences.cycleSpeed(); revision++; }
        catch(IOException error) { show("保存设置失败："+failure(error),true); }
    }
}
