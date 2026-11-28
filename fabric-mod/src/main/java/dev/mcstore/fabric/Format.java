package dev.mcstore.fabric;

import com.google.gson.*;
import java.io.*;
import java.nio.*;
import java.nio.charset.*;
import java.nio.file.*;
import java.security.*;
import java.util.*;
import java.util.zip.*;

/** Self-describing file containers v1-v5. New writes use the entity-free1024 codebook. */
public final class Format {
    public static final int MAX_FILE = 64 * 1024 * 1024;
    public static final int MAX_STORED = 16 * 1024 * 1024;
    public static final String OLD = "stable256-v1", PREVIOUS = "stable512-v1", LEGACY2048 = "stable2048-v1", CURRENT = "stable1024-v1";
    private static final byte[] MAGIC = "MCSTORE1".getBytes(StandardCharsets.US_ASCII);
    private static final Gson GSON = new GsonBuilder().disableHtmlEscaping().create();

    public record Header(int version, String id, String name, int size, int storedSize,
                         String sha256, String compression, String palette, int sections,
                         int width, int depth, int height, int offset) {
        public int capacity() { return Format.capacity(palette); }
        public int blocks() { return sections * 4096; }
    }
    public record Prepared(Header header, byte[] encoded) {}

    private Format() {}
    public static int capacity(String palette) {
        return 4096 * bits(palette) / 8;
    }
    public static int bits(String palette) {
        if (CURRENT.equals(palette)) return 10;
        if (LEGACY2048.equals(palette)) return 11;
        if (PREVIOUS.equals(palette)) return 9;
        if (OLD.equals(palette)) return 8;
        throw new IllegalArgumentException("不支持的方块编码表");
    }
    public static void validateName(String name) throws IOException {
        if (name == null || name.isEmpty() || name.equals(".") || name.equals("..")
                || name.getBytes(StandardCharsets.UTF_8).length > 240 || name.endsWith(" ") || name.endsWith(".")
                || java.util.regex.Pattern.compile("[<>:\"/\\\\|?*\\x00-\\x1f]").matcher(name).find()
                || name.split("\\.")[0].toUpperCase(Locale.ROOT).matches("CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]"))
            throw new IOException("文件名不安全或过长，请先重命名");
    }
    public static int[] layout(int count, boolean legacy) {
        int width = (int) Math.ceil(Math.pow(count, 1.0 / 3));
        if (legacy) width = Math.min(8, width);
        int depth = (int) Math.ceil(Math.sqrt((double) count / width));
        if (legacy) depth = Math.min(8, depth);
        int height = (count + width * depth - 1) / (width * depth);
        if (!legacy && height > 8) {
            height = 8;
            width = (int) Math.ceil(Math.sqrt((count + 7) / 8));
            depth = (count + width * 8 - 1) / (width * 8);
        }
        return new int[]{width, depth, height};
    }
    public static int[] tileOffset(int index, Header header) {
        return new int[]{index % header.width * 16, index / (header.width * header.depth) * 16,
                        index / header.width % header.depth * 16};
    }
    public static Prepared encode(Path path) throws IOException {
        if (!Files.isRegularFile(path) || Files.size(path) > MAX_FILE) throw new IOException("请选择不超过64 MiB的普通文件");
        byte[] raw;
        try (InputStream input = Files.newInputStream(path)) { raw = input.readNBytes(MAX_FILE + 1); }
        return encode(raw, path.getFileName().toString());
    }
    public static Prepared encode(byte[] raw, String name) throws IOException {
        validateName(name);
        if (raw.length > MAX_FILE) throw new IOException("源文件超过64 MiB");
        byte[] compressed = compress(raw);
        boolean useCompression = compressed != null && compressed.length < raw.length;
        byte[] stored = useCompression ? compressed : raw;
        if (stored.length > MAX_STORED) throw new IOException("压缩后超过16 MiB，建议先拆分文件");
        JsonObject info = new JsonObject();
        info.addProperty("version", 5); info.addProperty("id", UUID.randomUUID().toString().replace("-", "").substring(0, 12));
        info.addProperty("name", name); info.addProperty("size", raw.length); info.addProperty("stored_size", stored.length);
        info.addProperty("sha256", hash(raw)); info.addProperty("compression", useCompression ? "zlib" : "raw");
        info.addProperty("palette", CURRENT); info.addProperty("bits_per_block", 10);
        info.addProperty("sections", 1); info.addProperty("width", 1); info.addProperty("depth", 1); info.addProperty("height", 1);
        for (int attempt = 0; attempt < 10; attempt++) {
            byte[] json = GSON.toJson(info).getBytes(StandardCharsets.UTF_8);
            int count = (12 + json.length + stored.length + capacity(CURRENT) - 1) / capacity(CURRENT);
            int[] dimensions = layout(count, false);
            if (info.get("sections").getAsInt() == count && info.get("width").getAsInt() == dimensions[0]
                    && info.get("depth").getAsInt() == dimensions[1] && info.get("height").getAsInt() == dimensions[2]) {
                byte[] encoded = ByteBuffer.allocate(12 + json.length + stored.length).put(MAGIC).putInt(json.length).put(json).put(stored).array();
                return new Prepared(parse(encoded), encoded);
            }
            info.addProperty("sections", count); info.addProperty("width", dimensions[0]);
            info.addProperty("depth", dimensions[1]); info.addProperty("height", dimensions[2]);
        }
        throw new IOException("无法确定编码布局");
    }
    private static byte[] compress(byte[] raw) throws IOException {
        Deflater deflater = new Deflater(9);
        try {
            deflater.setInput(raw); deflater.finish();
            ByteArrayOutputStream result = new ByteArrayOutputStream(); byte[] buffer = new byte[65536];
            while (!deflater.finished()) {
                int count = deflater.deflate(buffer);
                if (result.size() + count > MAX_STORED) return null;
                result.write(buffer, 0, count);
            }
            return result.toByteArray();
        } finally { deflater.end(); }
    }
    private static int integer(JsonObject object, String key) {
        JsonElement value = object.get(key);
        if (value == null || !value.isJsonPrimitive() || !value.getAsJsonPrimitive().isNumber()
                || !value.toString().matches("-?(0|[1-9][0-9]*)")) throw new IllegalArgumentException("文件头数值非法: " + key);
        return Integer.parseInt(value.toString());
    }
    private static String string(JsonObject object, String key) {
        JsonElement value = object.get(key);
        if (value == null || !value.isJsonPrimitive() || !value.getAsJsonPrimitive().isString())
            throw new IllegalArgumentException("文件头字段非法: " + key);
        return value.getAsString();
    }
    public static Header parse(byte[] data) throws IOException {
        if (data.length < 12 || !Arrays.equals(MAGIC, Arrays.copyOf(data, 8))) throw new IOException("未找到MCStore文件头");
        int length = ByteBuffer.wrap(data, 8, 4).getInt();
        if (length < 2 || length > 4096 || 12 + length > data.length) throw new IOException("文件头长度非法或截断");
        try {
            String json = StandardCharsets.UTF_8.newDecoder().onMalformedInput(CodingErrorAction.REPORT)
                    .decode(ByteBuffer.wrap(data, 12, length)).toString();
            JsonObject info = JsonParser.parseString(json).getAsJsonObject();
            int version = integer(info, "version"), size = integer(info, "size"), stored = integer(info, "stored_size");
            String palette = string(info, "palette"), name = string(info, "name"), id = string(info, "id");
            String sha = string(info, "sha256"), compression = string(info, "compression");
            validateName(name);
            if (!(version == 5 && palette.equals(CURRENT) && integer(info, "bits_per_block") == 10
                    || version == 4 && palette.equals(LEGACY2048) && integer(info, "bits_per_block") == 11
                    || version == 3 && palette.equals(PREVIOUS) && integer(info, "bits_per_block") == 9
                    || (version == 1 || version == 2) && palette.equals(OLD)) || size < 0 || size > MAX_FILE
                    || stored < 0 || stored > MAX_STORED || !id.matches("[0-9a-f]{12}") || !sha.matches("[0-9a-f]{64}")
                    || !(compression.equals("raw") || compression.equals("zlib"))) throw new IOException("不支持或损坏的文件头");
            int count = (12 + length + stored + capacity(palette) - 1) / capacity(palette);
            int[] expected = layout(count, version == 1);
            int sections = integer(info, "sections"), width = integer(info, "width"), depth = integer(info, "depth"), height = integer(info, "height");
            if (sections != count || !Arrays.equals(expected, new int[]{width, depth, height})) throw new IOException("文件头布局校验失败");
            return new Header(version, id, name, size, stored, sha, compression, palette, sections, width, depth, height, 12 + length);
        } catch (RuntimeException | CharacterCodingException exception) { throw new IOException("文件头损坏: " + exception.getMessage(), exception); }
    }
    public static byte[] decode(byte[] encoded) throws IOException {
        Header header = parse(encoded); int end = header.offset + header.storedSize;
        if (end > encoded.length) throw new IOException("文件数据截断");
        byte[] raw;
        if (header.compression.equals("raw")) raw = Arrays.copyOfRange(encoded, header.offset, end);
        else {
            Inflater inflater = new Inflater();
            try {
                inflater.setInput(encoded, header.offset, header.storedSize);
                ByteArrayOutputStream output = new ByteArrayOutputStream(); byte[] buffer = new byte[65536];
                while (!inflater.finished()) {
                    int count = inflater.inflate(buffer);
                    if (output.size() + count > header.size) throw new IOException("解压数据超过声明大小");
                    output.write(buffer, 0, count);
                    if (count == 0 && !inflater.finished()) throw new IOException("压缩数据截断或需要字典");
                }
                if (inflater.getRemaining() != 0) throw new IOException("压缩数据包含额外内容");
                raw = output.toByteArray();
            } catch (DataFormatException exception) { throw new IOException("压缩数据损坏", exception); }
            finally { inflater.end(); }
        }
        if (raw.length != header.size || !hash(raw).equals(header.sha256)) throw new IOException("SHA-256校验失败，编码方块可能已被修改");
        return raw;
    }
    public static String hash(byte[] raw) {
        try { return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(raw)); }
        catch (NoSuchAlgorithmException impossible) { throw new IllegalStateException(impossible); }
    }
    public static short[] symbols(byte[] data, int offset, String palette) {
        int bytes = capacity(palette), bitsPerSymbol = bits(palette);
        short[] result = new short[4096]; int accumulator = 0, bits = 0, index = 0;
        for (int i = 0; i < bytes; i++) {
            int value = offset + i < data.length ? data[offset + i] & 255 : 0;
            accumulator = (accumulator << 8) | value; bits += 8;
            if (bits >= bitsPerSymbol) {
                bits -= bitsPerSymbol; result[index++] = (short) ((accumulator >>> bits) & ((1 << bitsPerSymbol) - 1));
                accumulator &= (1 << bits) - 1;
            }
        }
        return result;
    }
    public static byte[] bytes(short[] symbols, String palette) {
        if (symbols.length != 4096) throw new IllegalArgumentException("每个单元需要4096个符号");
        int bitsPerSymbol = bits(palette);
        byte[] result = new byte[capacity(palette)]; int accumulator = 0, bits = 0, index = 0;
        for (short symbol : symbols) {
            if (symbol < 0 || symbol >= 1 << bitsPerSymbol) throw new IllegalArgumentException("方块编号越界");
            accumulator = (accumulator << bitsPerSymbol) | symbol; bits += bitsPerSymbol;
            while (bits >= 8) { bits -= 8; result[index++] = (byte) (accumulator >>> bits); }
            accumulator &= (1 << bits) - 1;
        }
        return result;
    }
}
