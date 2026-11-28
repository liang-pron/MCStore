package dev.mcstore.fabric;

import com.google.gson.*;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.util.*;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.resources.Identifier;
import net.minecraft.world.level.block.*;
import net.minecraft.world.level.block.state.BlockState;
import net.minecraft.world.level.block.state.properties.Property;

/** Frozen codebooks and caches for neighbor-dependent non-data properties. Server thread only. */
public final class Palettes {
    private static Palettes instance;
    private record Codebook(BlockState[] states, Map<BlockState,Integer> canonical,
                            Map<Block,List<Property<?>>> properties, Map<BlockState,Integer> cache) {}
    private final Map<String,Codebook> books = new HashMap<>();
    private final Map<Block,Integer> old = new IdentityHashMap<>();
    private final BlockState[] oldStates = new BlockState[256];
    private Palettes() throws IOException {
        load(Format.CURRENT,"palette1024.json",1024);
        load(Format.LEGACY2048,"palette2048.json",2048);
        load(Format.PREVIOUS,"palette512.json",512);
        JsonArray definitions = resource("palette256.json");
        if (definitions.size()!=256) throw new IOException("256编码表不完整");
        for(int i=0;i<256;i++) {
            Block block=block(definitions.get(i).getAsString()); old.put(block,i); oldStates[i]=block.defaultBlockState();
        }
    }
    private void load(String id,String file,int size) throws IOException {
        JsonArray definitions = resource(file);
        if(definitions.size()!=size) throw new IOException("编码表不完整："+id);
        BlockState[] states = new BlockState[size];
        Map<BlockState,Integer> canonical = new IdentityHashMap<>();
        Map<Block,List<Property<?>>> attributes = new IdentityHashMap<>();
        for(int i=0;i<size;i++) {
            JsonObject def = definitions.get(i).getAsJsonObject();
            Block block = block(def.get("block").getAsString()); BlockState state = block.defaultBlockState();
            List<Property<?>> keys = new ArrayList<>();
            for(var entry:def.getAsJsonObject("properties").entrySet()) {
                Property<?> property = block.getStateDefinition().getProperty(entry.getKey());
                if(property==null) throw new IOException("方块缺少编码属性："+entry.getKey());
                state=withValue(state,property,entry.getValue().getAsString()); keys.add(property);
            }
            keys.sort(Comparator.comparing(Property::getName));
            List<Property<?>> previous=attributes.put(block,List.copyOf(keys));
            if(previous!=null&&!previous.equals(keys)) throw new IOException("同一方块的编码属性不一致");
            states[i]=state;
            if(id.equals(Format.CURRENT)&&state.hasBlockEntity()) throw new IOException("新编码表禁止使用方块实体："+block);
            if(canonical.put(state,i)!=null) throw new IOException("重复编码状态："+id);
        }
        books.put(id,new Codebook(states,canonical,attributes,new IdentityHashMap<>(canonical)));
    }
    public static Palettes get() throws IOException { if(instance==null) instance=new Palettes(); return instance; }
    private static JsonArray resource(String name) throws IOException {
        try(InputStream stream=Palettes.class.getResourceAsStream("/mcstore/"+name)) {
            if(stream==null) throw new IOException("缺少编码表资源："+name);
            return JsonParser.parseReader(new InputStreamReader(stream,StandardCharsets.UTF_8)).getAsJsonArray();
        }
    }
    private static Block block(String name) throws IOException {
        Block block=BuiltInRegistries.BLOCK.getValue(Identifier.parse(name));
        if(block==null||block==Blocks.AIR) throw new IOException("找不到编码方块："+name); return block;
    }
    private static <T extends Comparable<T>> BlockState withValue(BlockState state,Property<T> property,String text) throws IOException {
        return state.setValue(property,property.getValue(text).orElseThrow(()->new IOException("无效方块属性："+text)));
    }
    private static <T extends Comparable<T>> BlockState copy(BlockState from,BlockState to,Property<T> property) { return to.setValue(property,from.getValue(property)); }
    public BlockState state(int symbol) { return state(symbol,Format.CURRENT); }
    public BlockState state(int symbol,String palette) { return Format.OLD.equals(palette)?oldStates[symbol]:books.get(palette).states[symbol]; }
    public int symbol(BlockState state,String palette) {
        if(Format.OLD.equals(palette)) return old.getOrDefault(state.getBlock(),-1);
        Codebook book=books.get(palette); if(book==null) return -1;
        Integer cached=book.cache.get(state); if(cached!=null) return cached;
        List<Property<?>> keys=book.properties.get(state.getBlock()); int value=-1;
        if(keys!=null) {
            BlockState normalized=state.getBlock().defaultBlockState();
            for(Property<?> property:keys) normalized=copy(state,normalized,property);
            value=book.canonical.getOrDefault(normalized,-1);
        }
        book.cache.put(state,value); return value;
    }
    public byte[] bytes(BlockState[] cells,String palette) throws IOException {
        if(cells.length!=4096) throw new IOException("单元大小错误");
        short[] values=new short[4096];
        for(int i=0;i<4096;i++) {
            int value=symbol(cells[i],palette);
            if(value<0) throw new IOException("编码区域出现未知或被修改的方块，第"+i+"格");
            values[i]=(short)value;
        }
        return Format.bytes(values,palette);
    }
}
