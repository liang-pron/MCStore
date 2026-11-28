package dev.mcstore.fabric;

import java.io.IOException;
import java.nio.file.*;
import java.util.*;

public final class FormatTests {
    public static void main(String[] args) throws Exception {
        byte[] raw = new byte[20000]; new Random(42).nextBytes(raw);
        Format.Prepared prepared = Format.encode(raw, "中文😀.bin");
        check(Arrays.equals(raw, Format.decode(prepared.encoded())), "binary roundtrip");
        Format.Prepared empty = Format.encode(new byte[0], "empty.bin");
        check(Format.decode(empty.encoded()).length == 0, "empty file");
        Format.Prepared compressed = Format.encode(new byte[100000], "zeros.bin");
        check(compressed.header().compression().equals("zlib"), "compression");
        check(Format.decode(compressed.encoded()).length == 100000, "inflate roundtrip");
        for(String palette:new String[]{Format.CURRENT,Format.LEGACY2048,Format.PREVIOUS}) {
            short[] symbols = new short[4096]; for(int i=0;i<4096;i++) symbols[i]=(short)(i% (1<<Format.bits(palette)));
            check(Arrays.equals(symbols,Format.symbols(Format.bytes(symbols,palette),0,palette)),"all symbols "+palette);
        }
        short[] old = new short[4096]; for (int i = 0; i < old.length; i++) old[i] = (short) (i % 256);
        check(Arrays.equals(old, Format.symbols(Format.bytes(old, Format.OLD), 0, Format.OLD)), "old8bit");
        for (String invalid : new String[]{"../file", "CON", "name.", "C:hello", "a\\b", "line\nfeed", "a\nb\nc"}) {
            try { Format.validateName(invalid); throw new AssertionError("unsafe name accepted: " + invalid); }
            catch (IOException expected) {}
        }
        byte[] corrupt = prepared.encoded().clone(); corrupt[corrupt.length - 1] ^= 1;
        try { Format.decode(corrupt); throw new AssertionError("corrupt data accepted"); } catch (IOException expected) {}
        for (int count : new int[]{1, 3, 64, 257, 513, 3642, 4097}) check(Format.layout(count, false)[2] <= 8, "height");
        Path output = Path.of(args[0]).resolve("java-container.bin"); Files.write(output, prepared.encoded());
        Files.write(output.resolveSibling("java-source.bin"), raw);
        byte[] pythonSource = Files.readAllBytes(output.resolveSibling("python-source.bin"));
        for (int version = 1; version <= 5; version++) {
            byte[] fixture = Files.readAllBytes(output.resolveSibling("python-v" + version + ".bin"));
            check(Format.parse(fixture).version() == version, "Python version header");
            check(Arrays.equals(Format.decode(fixture), pythonSource), "Python legacy compatibility v" + version);
        }
        for(int count:new int[]{1,7,64,513,2607,4097}) {
            int[] layout=Format.layout(count,false), order=TransferPlan.columns(count,layout[0],layout[1],layout[2]);
            boolean[] seen=new boolean[count]; int column=-1;
            for(int value:order) {
                check(value>=0&&value<count&&!seen[value],"column traversal permutation"); seen[value]=true;
                check(value%(layout[0]*layout[1])>=column,"column traversal order"); column=value%(layout[0]*layout[1]);
            }
        }
        Path game=Path.of(args[0]).resolve("prefs-"+UUID.randomUUID());
        Preferences.load(game); Path selected=game.resolve("用户指定的取回目录"); Preferences.setOutput(selected); Preferences.cycleSpeed();
        int budget=Preferences.budgetMillis(); Preferences.load(game);
        check(Preferences.output().equals(selected.toAbsolutePath().normalize()),"persistent output path");
        check(Preferences.budgetMillis()==budget,"persistent speed");
        check(prepared.header().version()==5&&prepared.header().capacity()==5120,"new1024 format");
        System.out.println("FormatTests:1024/current,2048/512/256 legacy,Python v1-v5,binary,Unicode,compression,corruption,column traversal,persistent preferences passed");
    }
    private static void check(boolean condition, String message) { if (!condition) throw new AssertionError(message); }
}
