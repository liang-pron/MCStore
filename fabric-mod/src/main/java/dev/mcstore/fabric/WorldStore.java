package dev.mcstore.fabric;

import com.google.gson.*;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicReference;
import java.util.function.Consumer;
import net.minecraft.core.BlockPos;
import net.minecraft.nbt.CompoundTag;
import net.minecraft.server.MinecraftServer;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.util.ProblemReporter;
import net.minecraft.world.entity.*;
import net.minecraft.world.level.ChunkPos;
import net.minecraft.world.level.block.Block;
import net.minecraft.world.level.block.state.BlockState;
import net.minecraft.world.level.chunk.*;
import net.minecraft.network.protocol.game.ClientboundLevelChunkWithLightPacket;
import net.minecraft.world.level.storage.*;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

/** Server-thread world operations; only encoding/validation/filesystem IO leave that thread. */
public final class WorldStore {
    private static final Logger LOG = LoggerFactory.getLogger("MCStore");
    private static final Gson GSON = new GsonBuilder().disableHtmlEscaping().setPrettyPrinting().create();
    public static final ExecutorService IO = Executors.newSingleThreadExecutor(runnable -> {
        Thread thread = new Thread(runnable, "mcstore-files"); thread.setDaemon(true); return thread;
    });
    private static final Map<MinecraftServer, Session> SESSIONS = new IdentityHashMap<>();
    public record Update(String text, int completed, int total, boolean finished, boolean error, Path output) {
        public Update(String text,int completed,int total,boolean finished,boolean error) { this(text,completed,total,finished,error,null); }
    }
    public record Entry(String id, String name, int x, int y, int z, int size, int sections,
                        int width, int depth, int height, String palette, String status) {
        public BlockPos origin() { return new BlockPos(x, y, z); }
        public String key() { return id + "@" + x + "," + y + "," + z; }
        public static Entry of(Format.Header header, BlockPos origin, String status) {
            return new Entry(header.id(), header.name(), origin.getX(), origin.getY(), origin.getZ(), header.size(),
                    header.sections(), header.width(), header.depth(), header.height(), header.palette(), status);
        }
    }
    public record Discovery(List<Entry> entries, int unreadable) {}

    private WorldStore() {}
    public static Session session(MinecraftServer server) throws IOException {
        Session existing = SESSIONS.get(server);
        if (existing != null) return existing;
        Session created = new Session(server); SESSIONS.put(server, created); return created;
    }
    public static void tick(MinecraftServer server) {
        Session session = SESSIONS.get(server); if (session != null) session.tick();
    }
    public static void stop(MinecraftServer server) {
        Session session = SESSIONS.remove(server); if (session != null) session.cancel();
    }
    public static BlockPos nearbyOrigin(BlockPos player) {
        return new BlockPos(Math.floorDiv(player.getX() + 17, 16) * 16,
                Math.floorDiv(player.getY() + 16, 16) * 16, Math.floorDiv(player.getZ() + 17, 16) * 16);
    }
    private static boolean overlaps(Entry existing, BlockPos origin, Format.Header header) {
        return origin.getX() < existing.x + existing.width * 16 && origin.getX() + header.width() * 16 > existing.x
                && origin.getZ() < existing.z + existing.depth * 16 && origin.getZ() + header.depth() * 16 > existing.z
                && origin.getY() < existing.y + existing.height * 16 && origin.getY() + header.height() * 16 > existing.y;
    }

    public static final class Session {
        private final MinecraftServer server;
        private final ServerLevel level;
        private final Path index;
        private final LinkedHashMap<String, Entry> entries = new LinkedHashMap<>();
        private Job job;
        private Session(MinecraftServer server) throws IOException {
            this.server = server; level = server.overworld(); index = server.getWorldPath(LevelResource.ROOT).resolve("mcstore-index.json");
            if (Files.exists(index)) {
                if (Files.size(index) > 4 * 1024 * 1024) throw new IOException("MCStore索引过大，未覆盖原文件");
                try {
                    Entry[] saved = GSON.fromJson(Files.readString(index, StandardCharsets.UTF_8), Entry[].class);
                    if (saved == null || saved.length > 8192) throw new IOException("MCStore索引损坏");
                    for (Entry entry : saved) {
                        Format.validateName(entry.name);
                        if (entry.id == null || !entry.id.matches("[0-9a-f]{12}") || entry.sections < 1 || entry.sections > 4097
                                || entry.size < 0 || entry.size > Format.MAX_FILE
                                || entry.width < 1 || entry.width > 128 || entry.depth < 1 || entry.depth > 128 || entry.height < 1 || entry.height > 24
                                || (long) entry.width * entry.depth * entry.height < entry.sections
                                || Math.abs((long) entry.x) + entry.width * 16L >= 30_000_000
                                || Math.abs((long) entry.z) + entry.depth * 16L >= 30_000_000
                                || level.isOutsideBuildHeight(entry.y) || level.isOutsideBuildHeight(entry.y + entry.height * 16 - 1)
                                || !Set.of("complete", "pending", "failed").contains(entry.status)
                                || !(Format.CURRENT.equals(entry.palette) || Format.LEGACY2048.equals(entry.palette) || Format.PREVIOUS.equals(entry.palette) || Format.OLD.equals(entry.palette))) throw new IOException("MCStore索引字段损坏");
                        entries.put(entry.key(), entry);
                    }
                } catch (RuntimeException exception) { throw new IOException("MCStore索引损坏，未覆盖原文件", exception); }
            }
        }
        public boolean busy() { return job != null; }
        public List<Entry> entries() { return entries.values().stream().sorted(Comparator.comparing(Entry::name).thenComparing(Entry::key)).toList(); }
        private void save() throws IOException {
            Path temporary = Files.createTempFile(index.getParent(), "mcstore-index-", ".tmp");
            try {
                Files.writeString(temporary, GSON.toJson(entries.values()), StandardCharsets.UTF_8);
                Files.move(temporary, index, StandardCopyOption.REPLACE_EXISTING, StandardCopyOption.ATOMIC_MOVE);
            } finally { Files.deleteIfExists(temporary); }
        }
        private void remember(Entry entry) throws IOException { entries.put(entry.key(), entry); save(); }
        public void startImport(BlockPos origin, Format.Prepared prepared, Consumer<Update> listener) throws IOException {
            if (busy()) throw new IOException("已有任务正在运行，请等待或取消");
            discover();
            Format.Header header = prepared.header();
            if (level.isOutsideBuildHeight(origin.getY()) || level.isOutsideBuildHeight(origin.getY() + header.height() * 16 - 1))
                throw new IOException("高度不足，请移动到较低的位置");
            if (Math.abs((long) origin.getX()) + header.width() * 16L >= 30_000_000
                    || Math.abs((long) origin.getZ()) + header.depth() * 16L >= 30_000_000) throw new IOException("超出世界坐标边界");
            for (Entry entry : entries.values()) if (!entry.status.equals("failed") && overlaps(entry, origin, header))
                throw new IOException("生成范围与已登记文件重叠，请移动到另一片空地");
            Palettes.get();
            Entry entry = Entry.of(header, origin, "pending"); remember(entry);
            job = new ImportJob(this, entry, prepared, listener);
            listener.accept(new Update("开始存入 " + header.name(), 0, header.sections(), false, false));
        }
        public void startExport(Entry entry, Path output, Consumer<Update> listener) throws IOException {
            if (busy()) throw new IOException("已有任务正在运行，请等待或取消");
            if (!entry.equals(entries.get(entry.key()))) throw new IOException("文件记录已变化，请刷新列表后重试");
            if (!entry.status.equals("complete")) throw new IOException("此文件尚未完整生成");
            Palettes.get(); job = new ExportJob(this, entry, output, listener);
            listener.accept(new Update("开始读取 " + entry.name, 0, entry.sections, false, false));
        }
        public Discovery discover() throws IOException {
            if (busy()) return new Discovery(entries(), 0);
            int unreadable = 0; boolean changed = false;
            for (Entity entity : level.getAllEntities()) {
                if (!(entity instanceof Marker) || !entity.entityTags().contains("mcstore_complete")) continue;
                CompoundTag data = markerData(entity); String id = data.getStringOr("id", "");
                if (!id.matches("[0-9a-f]{12}")) continue;
                String key = id + "@" + entity.blockPosition().getX() + "," + entity.blockPosition().getY() + "," + entity.blockPosition().getZ();
                if (entries.containsKey(key) && entries.get(key).status.equals("complete")) continue;
                try {
                    BlockState[] cells = snapshotIfLoaded(level, entity.blockPosition());
                    if (cells == null) { unreadable++; continue; }
                    Format.Header header = identify(cells, id).header;
                    entries.put(key, Entry.of(header, entity.blockPosition(), "complete")); changed = true;
                } catch (IOException exception) { unreadable++; LOG.warn("Could not inspect MCStore marker {}: {}", id, exception.getMessage()); }
            }
            if (changed) save(); return new Discovery(entries(), unreadable);
        }
        public void tick() {
            if (job == null) return;
            try { if (job.tick()) { job.close(); job = null; } }
            catch (Exception exception) {
                Job failed = job; job = null; failed.abort(exception);
                LOG.error("MCStore task failed", exception);
            }
        }
        public void cancel() {
            if (job != null) { Job cancelled = job; job = null; cancelled.abort(new IOException("任务已取消；已放置的方块会保留")); }
        }
    }
    private record Identified(Format.Header header, byte[] bytes) {}
    private static Identified identify(BlockState[] cells, String id) throws IOException {
        IOException error = null;
        for (String palette : new String[]{Format.CURRENT, Format.LEGACY2048, Format.PREVIOUS, Format.OLD}) {
            try {
                byte[] bytes = Palettes.get().bytes(cells, palette); Format.Header header = Format.parse(bytes);
                if (!header.palette().equals(palette) || !header.id().equals(id)) throw new IOException("定位标记和文件头不匹配");
                return new Identified(header, bytes);
            } catch (IOException exception) { error = exception; }
        }
        throw new IOException("无法识别256/512/1024/2048文件头: " + error.getMessage(), error);
    }
    private static CompoundTag markerData(Entity entity) {
        TagValueOutput output = TagValueOutput.createWithContext(ProblemReporter.DISCARDING, entity.level().registryAccess());
        entity.saveWithoutId(output); return output.buildResult().getCompoundOrEmpty("data");
    }
    private static Marker anchor(ServerLevel level, BlockPos origin, String id, String palette) {
        Marker marker = new Marker(EntityTypes.MARKER, level); CompoundTag tag = new CompoundTag(), data = new CompoundTag();
        data.putInt("mcstore", 1); data.putString("id", id); data.putString("palette", palette); tag.put("data", data);
        marker.load(TagValueInput.create(ProblemReporter.DISCARDING, level.registryAccess(), tag));
        marker.setPos(origin.getX() + .5, origin.getY(), origin.getZ() + .5);
        marker.addTag("mcstore"); marker.addTag("mcstore_pending"); marker.addTag("mcstore_" + id);
        if (!level.addFreshEntity(marker)) throw new IllegalStateException("无法创建定位标记");
        return marker;
    }
    private static BlockState[] snapshotIfLoaded(ServerLevel level, BlockPos origin) {
        for (int dx : new int[]{0, 15}) for (int dz : new int[]{0, 15})
            if (level.getChunkSource().getChunkNow((origin.getX() + dx) >> 4, (origin.getZ() + dz) >> 4) == null) return null;
        BlockState[] cells = new BlockState[4096];
        if(((origin.getX()|origin.getY()|origin.getZ())&15)==0) {
            LevelChunk chunk=level.getChunkSource().getChunkNow(origin.getX()>>4,origin.getZ()>>4);
            LevelChunkSection section=chunk.getSection(chunk.getSectionIndex(origin.getY()));
            for(int i=0;i<4096;i++) cells[i]=section.getBlockState(i&15,i>>8,(i>>4)&15);
            return cells;
        }
        BlockPos.MutableBlockPos position = new BlockPos.MutableBlockPos();
        for (int i = 0; i < 4096; i++) cells[i] = level.getBlockState(position.set(origin.getX() + (i & 15), origin.getY() + (i >> 8), origin.getZ() + ((i >> 4) & 15)));
        return cells;
    }

    private abstract static class Job {
        final Session session; final Entry entry; final ServerLevel level; final Consumer<Update> listener;
        final Set<Long> owned = new HashSet<>(); final Set<Long> window = new HashSet<>();
        final AtomicBoolean cancelled = new AtomicBoolean(); final long anchorChunk;
        final int[] order; final long started=System.nanoTime();
        final long budgetNanos=Preferences.budgetMillis()*1_000_000L;
        final Map<Long,LevelChunk> ready=new HashMap<>();
        long deadline; int part, cursor; BlockPos tile; int lastReported = -1;
        Job(Session session, Entry entry, Consumer<Update> listener) {
            this.session = session; this.entry = entry; this.level = session.level; this.listener = listener;
            anchorChunk = ChunkPos.pack(entry.x >> 4, entry.z >> 4);
            order=TransferPlan.columns(entry.sections,entry.width,entry.depth,entry.height);
        }
        abstract boolean tick() throws Exception;
        void force(long chunk) throws IOException {
            if (level.getForceLoadedChunks().contains(chunk)) return;
            if (level.getForceLoadedChunks().size() >= 256) throw new IOException("强制加载区块已达到256上限");
            ChunkPos pos = ChunkPos.unpack(chunk);
            if (!level.setChunkForced(pos.x(), pos.z(), true)) throw new IOException("无法加载目标区块");
            owned.add(chunk);
        }
        boolean prepare(BlockPos origin) throws IOException {
            if (tile == null) {
                Set<Long> needed=new HashSet<>(); needed.add(anchorChunk);
                Set<Integer> columns=new HashSet<>();
                for(int next=part;next<order.length;next++) {
                    int index=order[next],column=index%(entry.width*entry.depth);
                    if(!columns.contains(column)&&columns.size()>=8) break;
                    columns.add(column);
                    int x=entry.x+index%entry.width*16,z=entry.z+(index/entry.width%entry.depth)*16;
                    for(int dx:new int[]{0,15}) for(int dz:new int[]{0,15}) needed.add(ChunkPos.pack((x+dx)>>4,(z+dz)>>4));
                }
                for(long chunk:new HashSet<>(owned)) if(!needed.contains(chunk)) {
                    beforeRelease(chunk); ChunkPos pos=ChunkPos.unpack(chunk); level.setChunkForced(pos.x(),pos.z(),false); owned.remove(chunk);
                }
                window.clear(); ready.clear(); force(anchorChunk); tile = origin; cursor = 0; deadline = System.nanoTime() + 30_000_000_000L;
                for (int dx : new int[]{0, 15}) for (int dz : new int[]{0, 15}) {
                    long chunk = ChunkPos.pack((origin.getX() + dx) >> 4, (origin.getZ() + dz) >> 4);
                    window.add(chunk); force(chunk);
                }
                for(long chunk:needed) if(!level.getForceLoadedChunks().contains(chunk)&&level.getForceLoadedChunks().size()<248) force(chunk);
            }
            for (long chunk : window) {
                ChunkPos pos = ChunkPos.unpack(chunk);
                if (level.getChunkSource().getChunkNow(pos.x(), pos.z()) == null) {
                    if (System.nanoTime() > deadline) throw new IOException("等待区块加载超时");
                    return false;
                }
                ready.put(chunk,level.getChunkSource().getChunkNow(pos.x(),pos.z()));
            }
            return true;
        }
        void beforeRelease(long chunk) {}
        void releaseWindow() { window.clear(); ready.clear(); tile=null; cursor=0; }
        void close() {
            releaseWindow();
            for (long chunk : owned) { beforeRelease(chunk); ChunkPos pos = ChunkPos.unpack(chunk); level.setChunkForced(pos.x(), pos.z(), false); }
            owned.clear();
        }
        void report(String action, int total) {
            int percent = (int) ((long) part * 100 / Math.max(1, total));
            if (percent != lastReported) {
                lastReported = percent; double seconds=Math.max(.001,(System.nanoTime()-started)/1_000_000_000.0);
                double rate=(double)part*Format.capacity(entry.palette)/1048576/seconds;
                long remaining=part==0?0:Math.round(seconds*(total-part)/part);
                listener.accept(new Update(action+" "+percent+"% · "+String.format(Locale.ROOT,"%.2f MiB/s",rate)+" · 预计剩余 "+remaining+" 秒",part,total,false,false));
            }
        }
        String elapsed() { return String.format(Locale.ROOT,"%.1f 秒",(System.nanoTime()-started)/1_000_000_000.0); }
        void abort(Exception exception) {
            synchronized(cancelled) { cancelled.set(true); }
            close(); listener.accept(new Update(exception.getMessage(), 0, 1, true, true));
        }
    }
    private static final class ImportJob extends Job {
        final Format.Prepared prepared; Marker marker; short[] values; boolean complete;
        final Map<Long,LevelChunk> dirty=new HashMap<>();
        ImportJob(Session session, Entry entry, Format.Prepared prepared, Consumer<Update> listener) {
            super(session, entry, listener); this.prepared = prepared;
        }
        @Override boolean tick() throws Exception {
            Format.Header header = prepared.header();
            long stop=System.nanoTime()+budgetNanos;
            Palettes palettes=Palettes.get(); BlockPos.MutableBlockPos position = new BlockPos.MutableBlockPos();
            do {
            int index=order[part]; int[] offset = Format.tileOffset(index, header);
            if (!prepare(entry.origin().offset(offset[0], offset[1], offset[2]))) return false;
            if (marker == null) marker = anchor(level, entry.origin(), entry.id,header.palette());
            if (values == null) values = Format.symbols(prepared.encoded(), index * header.capacity(), header.palette());
            while (cursor < 4096) {
                if((cursor&127)==0&&System.nanoTime()>=stop) return false;
                BlockState state = palettes.state(values[cursor],header.palette());
                position.set(tile.getX() + (cursor & 15), tile.getY() + (cursor >> 8), tile.getZ() + ((cursor >> 4) & 15));
                long key=ChunkPos.pack(position.getX()>>4,position.getZ()>>4); LevelChunk chunk=ready.get(key);
                BlockState old=chunk.setBlockState(position,state,Block.UPDATE_KNOWN_SHAPE|Block.UPDATE_SUPPRESS_DROPS|Block.UPDATE_SKIP_ON_PLACE|Block.UPDATE_SKIP_BLOCK_ENTITY_SIDEEFFECTS);
                if(old!=null) level.updatePOIOnBlockStateChange(position,old,state);
                if(old==null&&chunk.getBlockState(position)!=state) throw new IOException("无法放置方块："+position.toShortString());
                dirty.put(key,chunk);
                cursor++;
            }
            values = null; part++; releaseWindow(); report("正在存入", header.sections());
            if(part==header.sections()||order[part]%(header.width()*header.depth())!=index%(header.width()*header.depth())) flush();
            if (part == header.sections()) {
                complete = true; marker.removeTag("mcstore_pending"); marker.addTag("mcstore_complete");
                session.remember(Entry.of(header, entry.origin(), "complete"));
                listener.accept(new Update("存入完成：" + header.name()+"（用时 "+elapsed()+"）", part, part, true, false)); return true;
            }
            } while(System.nanoTime()<stop);
            return false;
        }
        private void flush() { for(long key:new HashSet<>(dirty.keySet())) beforeRelease(key); }
        @Override void beforeRelease(long key) {
            LevelChunk chunk=dirty.remove(key); if(chunk==null) return;
            var players=level.getChunkSource().chunkMap.getPlayers(chunk.getPos(),false);
            if(!players.isEmpty()) {
                var packet=new ClientboundLevelChunkWithLightPacket(chunk,level.getChunkSource().getLightEngine(),null,null);
                for(var player:players) player.connection.send(packet);
            }
        }
        @Override void close() { flush(); super.close(); }
        @Override void abort(Exception exception) {
            if (!complete) {
                if (marker != null) { marker.removeTag("mcstore_pending"); marker.addTag("mcstore_failed"); }
                try { session.remember(new Entry(entry.id, entry.name, entry.x, entry.y, entry.z, entry.size, entry.sections,
                        entry.width, entry.depth, entry.height, entry.palette, "failed")); }
                catch (IOException indexFailure) { LOG.error("Could not persist failed import", indexFailure); }
            }
            super.abort(exception);
        }
    }
    private static final class ExportJob extends Job {
        final Path output;
        byte[] encoded;
        final AtomicReference<Path> committed=new AtomicReference<>();
        Format.Header header; CompletableFuture<Path> writing;
        ExportJob(Session session, Entry entry, Path output, Consumer<Update> listener) { super(session, entry, listener); this.output = output; }
        @Override boolean tick() throws Exception {
            if (writing != null) {
                if (!writing.isDone()) return false;
                Path result;
                try { result = writing.join(); }
                catch (CompletionException error) {
                    if (error.getCause() instanceof FileAlreadyExistsException) throw new IOException("取回目录已有同名文件，请先重命名或移走：" + entry.name);
                    if (error.getCause() instanceof IOException cause) throw cause;
                    throw error;
                }
                listener.accept(new Update("取回完成（用时 "+elapsed()+"）。已保存到："+result,part,part,true,false,result)); return true;
            }
            long stop=System.nanoTime()+budgetNanos;
            do {
            int index=order[part]; int[] offset = header == null ? new int[]{0, 0, 0} : Format.tileOffset(index, header);
            if (!prepare(entry.origin().offset(offset[0], offset[1], offset[2]))) return false;
            BlockState[] cells=snapshotIfLoaded(level,tile);
            if(cells==null) return false;
            byte[] bytes;
            if (header == null) {
                Identified first = identify(cells, entry.id); header = first.header; bytes = first.bytes;
                if(header.sections()!=entry.sections||header.width()!=entry.width||header.depth()!=entry.depth||header.height()!=entry.height
                        ||!header.palette().equals(entry.palette)) throw new IOException("索引与方块文件头不一致，请重新发现文件");
                encoded=new byte[header.sections()*header.capacity()];
            }
            else bytes = Palettes.get().bytes(cells, header.palette());
            System.arraycopy(bytes,0,encoded,index*header.capacity(),bytes.length); part++; releaseWindow(); report("正在读取", header.sections());
            if (part == header.sections()) {
                close(); byte[] content = encoded;
                listener.accept(new Update("正在校验并写出文件…", part, part, false, false));
                writing = CompletableFuture.supplyAsync(() -> {
                    try { return writeOutput(content, output, cancelled, committed); }
                    catch (IOException exception) { throw new CompletionException(exception); }
                }, IO);
                return false;
            }
            } while(System.nanoTime()<stop);
            return false;
        }
        @Override void abort(Exception exception) {
            synchronized(cancelled) {
                Path published=committed.get();
                if(published!=null) {
                    close(); listener.accept(new Update("文件已完成保存："+published,part,Math.max(1,part),true,false,published)); return;
                }
                super.abort(exception);
            }
        }
    }
    public static Path writeOutput(byte[] encoded, Path directory, AtomicBoolean cancelled) throws IOException {
        return writeOutput(encoded,directory,cancelled,new AtomicReference<>());
    }
    private static Path writeOutput(byte[] encoded,Path directory,AtomicBoolean cancelled,AtomicReference<Path> committed) throws IOException {
        byte[] raw = Format.decode(encoded); Format.Header header = Format.parse(encoded);
        if (cancelled.get()) throw new IOException("任务已取消");
        Path root = directory.toAbsolutePath().normalize(); Files.createDirectories(root);
        Path destination = root.resolve(header.name()).normalize();
        if (!destination.getParent().equals(root)) throw new IOException("输出文件名不安全");
        Path temporary = Files.createTempFile(root, ".mcstore-", ".tmp");
        try {
            try (OutputStream stream = Files.newOutputStream(temporary)) {
                for (int offset = 0; offset < raw.length; offset += 65536) {
                    if (cancelled.get()) throw new IOException("任务已取消");
                    stream.write(raw, offset, Math.min(65536, raw.length - offset));
                }
            }
            synchronized(cancelled) {
                if (cancelled.get()) throw new IOException("任务已取消");
                Files.move(temporary, destination); committed.set(destination);
            }
            return destination;
        } finally { Files.deleteIfExists(temporary); }
    }
}
