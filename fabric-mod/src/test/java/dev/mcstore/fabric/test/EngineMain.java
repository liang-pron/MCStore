package dev.mcstore.fabric.test;

import dev.mcstore.fabric.*;
import java.nio.file.*;
import java.util.*;
import java.util.function.Consumer;
import net.minecraft.core.BlockPos;
import net.minecraft.core.registries.Registries;
import net.minecraft.gametest.framework.*;
import net.minecraft.resources.*;
import net.minecraft.server.MinecraftServer;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.world.level.ChunkPos;
import net.minecraft.world.level.block.*;
import net.minecraft.world.level.block.state.BlockState;

/** Runs the actual production world jobs on Mojang's isolated GameTest server. */
public final class EngineMain {
    public static void main(String[] args) throws Exception {
        TestFunctionLoader.registerLoader(register -> register.accept(
                ResourceKey.create(Registries.TEST_FUNCTION, Identifier.parse("mcstore:roundtrip")), EngineMain::run));
        net.minecraft.gametest.Main.main(args);
    }
    private static void run(GameTestHelper helper) {
        try { new Journey(helper).start(); }
        catch (Exception error) { error.printStackTrace(); helper.fail(error.toString()); }
    }
    private static final class Journey {
        final GameTestHelper helper;
        final MinecraftServer server;
        final ServerLevel level;
        final Path base = Path.of(System.getProperty("mcstore.testdir"));
        final byte[] raw = new byte[24000];
        final BlockPos origin = new BlockPos(301, 96, -19); // Deliberately crosses chunk boundaries.
        WorldStore.Session session; Format.Prepared prepared; WorldStore.Entry entry;
        WorldStore.Update result; int phase,legacyVersion=1; long preexisting; Set<Long> baseline;
        Format.Prepared legacy;
        final Consumer<WorldStore.Update> listener = update -> {
            if (update.finished()) { result = update; System.out.println("MCSTORE_TEST " + update); }
        };
        Journey(GameTestHelper helper) { this.helper = helper; level = helper.getLevel(); server = level.getServer(); new Random(314159).nextBytes(raw); }
        void start() throws Exception {
            for (int i = 0; i < 1024; i++) {
                helper.assertTrue(Palettes.get().symbol(Palettes.get().state(i), Format.CURRENT) == i,"1024 registry resolution");
                helper.assertTrue(!Palettes.get().state(i).hasBlockEntity(),"new codebook has a block entity");
            }
            prepared = Format.encode(raw, "模组往返.bin");
            Files.write(base.resolve("source.bin"), raw);
            preexisting = ChunkPos.pack(origin.getX() >> 4, origin.getZ() >> 4);
            level.setChunkForced(origin.getX() >> 4, origin.getZ() >> 4, true);
            baseline = new HashSet<>(level.getForceLoadedChunks());
            session = WorldStore.session(server); session.startImport(origin, prepared, listener);
            helper.runBeforeTestEnd(() -> WorldStore.stop(server));
            helper.onEachTick(() -> {
                try { step(); }
                catch (Exception error) { error.printStackTrace(); helper.fail(error.toString()); }
            });
        }
        void step() throws Exception {
            WorldStore.tick(server);
            if (session.busy()) return;
            helper.assertTrue(result != null && result.finished(), "missing job completion");
            if (phase == 0) {
                helper.assertTrue(!result.error(), "import failed: " + result.text());
                helper.assertTrue(new HashSet<>(level.getForceLoadedChunks()).equals(baseline), "force ownership after import: " + level.getForceLoadedChunks() + " expected " + baseline);
                entry = session.entries().getFirst(); helper.assertTrue(entry.status().equals("complete"), "complete index");
                for(int part=0;part<prepared.header().sections();part++) {
                    int[] offset=Format.tileOffset(part,prepared.header());
                    for(int i=0;i<4096;i++) helper.assertTrue(level.getBlockEntity(origin.offset(offset[0]+(i&15),offset[1]+(i>>8),offset[2]+((i>>4)&15)))==null,"new storage created a block entity");
                }
                helper.assertTrue(session.discover().entries().size() == 1, "marker discovery");
                result = null; phase++; session.startExport(entry, base.resolve("exports"), listener);
            } else if (phase == 1) {
                helper.assertTrue(!result.error(), "export failed: " + result.text());
                helper.assertTrue(Arrays.equals(raw, Files.readAllBytes(base.resolve("exports/模组往返.bin"))), "roundtrip bytes");
                result = null; phase++; session.startExport(entry, base.resolve("exports"), listener);
            } else if (phase == 2) {
                helper.assertTrue(result.error(), "existing output overwritten");
                helper.assertTrue(Arrays.equals(raw, Files.readAllBytes(base.resolve("exports/模组往返.bin"))), "output preserved");
                level.setBlock(origin, Blocks.AIR.defaultBlockState(), Block.UPDATE_CLIENTS, 0);
                result = null; phase++; session.startExport(entry, base.resolve("corrupt"), listener);
            } else if (phase == 3) {
                helper.assertTrue(result.error(), "corrupt blocks accepted");
                helper.assertTrue(!Files.exists(base.resolve("corrupt/模组往返.bin")), "corrupt output written");
                // Restore the first cell so the saved world can be independently decoded.
                level.setBlock(origin, Palettes.get().state(Format.symbols(prepared.encoded(), 0, Format.CURRENT)[0]), Block.UPDATE_CLIENTS, 0);
                session.startImport(new BlockPos(512, 96, 512), Format.encode(raw, "取消测试.bin"), listener);
                WorldStore.tick(server); session.cancel();
                helper.assertTrue(!session.busy() && session.entries().stream().anyMatch(e -> e.status().equals("failed")), "cancel status");
                helper.assertTrue(new HashSet<>(level.getForceLoadedChunks()).equals(baseline), "force cleanup after cancel");
                WorldStore.stop(server); session = WorldStore.session(server);
                helper.assertTrue(session.entries().size() == 2, "persistent multi-file index");
                startLegacy(); phase=4;
            } else if(phase==4) {
                helper.assertTrue(!result.error(),"legacy import failed: "+result.text());
                WorldStore.Entry old=session.entries().stream().filter(e->e.id().equals(legacy.header().id())).findFirst().orElseThrow();
                result=null; phase=5; session.startExport(old,base.resolve("legacy-exports"),listener);
            } else if(phase==5) {
                helper.assertTrue(!result.error(),"legacy export failed: "+result.text());
                helper.assertTrue(Arrays.equals(Files.readAllBytes(base.getParent().resolve("python-source.bin")),
                        Files.readAllBytes(base.resolve("legacy-exports").resolve(legacy.header().name()))),"legacy bytes v"+legacyVersion);
                if(++legacyVersion<=4) { startLegacy(); phase=4; }
                else {
                    Files.writeString(base.resolve("engine-passed.txt"),"1024 entity-free and legacy v1-v4 production jobs,unaligned chunks,SHA256,no-overwrite,corruption,cancellation,force ownership,index reload passed");
                    System.out.println("MCSTORE_ENGINE_PASSED"); phase++; helper.succeed();
                }
            }
        }
        void startLegacy() throws Exception {
            byte[] content=Files.readAllBytes(base.getParent().resolve("python-v"+legacyVersion+".bin"));
            legacy=new Format.Prepared(Format.parse(content),content); result=null;
            session.startImport(new BlockPos(768+legacyVersion*80,96,768),legacy,listener);
        }
    }
}
