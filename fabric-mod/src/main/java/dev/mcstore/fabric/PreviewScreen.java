package dev.mcstore.fabric;

import net.minecraft.client.gui.GuiGraphicsExtractor;
import net.minecraft.client.gui.components.Button;
import net.minecraft.client.gui.screens.Screen;
import net.minecraft.core.BlockPos;
import net.minecraft.network.chat.Component;
import net.minecraft.server.MinecraftServer;

public final class PreviewScreen extends Screen {
    private final Format.Prepared prepared; private final BlockPos origin; private final MinecraftServer server;
    public PreviewScreen(Format.Prepared prepared, BlockPos origin, MinecraftServer server) {
        super(Component.literal("确认文件存储范围")); this.prepared = prepared; this.origin = origin; this.server = server;
    }
    @Override protected void init() {
        addRenderableWidget(Button.builder(Component.literal("确认并开始生成"), button -> MCStoreClient.startImport(prepared, origin, server)).bounds(width / 2 - 148, height - 37, 144, 20).build());
        addRenderableWidget(Button.builder(Component.literal("返回"), button -> onClose()).bounds(width / 2 + 4, height - 37, 144, 20).build());
    }
    @Override public boolean isPauseScreen() { return false; }
    @Override public void onClose() { minecraft.setScreenAndShow(new StoreScreen()); }
    @Override public void extractRenderState(GuiGraphicsExtractor graphics, int mouseX, int mouseY, float delta) {
        int x = Math.max(16, (width - 460) / 2), w = Math.min(460, width - 32);
        graphics.fill(x - 9, 12, x + w + 9, height - 12, 0xA0141822);
        graphics.centeredText(font, title, width / 2, 24, 0xFFFFFFFF);
        Format.Header h = prepared.header();
        String[] lines = {font.plainSubstrByWidth("文件：" + h.name(),w), "原始 " + h.size() + " 字节 → 保存 " + h.storedSize() + " 字节",
                "1024种状态，每方块10位，无方块实体；共 " + String.format("%,d", h.blocks()) + " 个方块",
                "起点：" + origin.toShortString(), "范围：" + h.width() * 16 + " × " + h.height() * 16 + " × " + h.depth() * 16 + " 格（向东、南、上方）",
                "将覆盖范围内原有方块，请确认是空地。", "生成中可以关闭面板；离开世界将取消未完成任务。"};
        int y = 48;
        for (int i = 0; i < lines.length; i++) y = graphics.textWithWordWrap(font, Component.literal(lines[i]), x, y, w, i == 5 ? 0xFFFFC67A : 0xFFEEEEEE) + (height<260?4:7);
        super.extractRenderState(graphics, mouseX, mouseY, delta);
    }
}
