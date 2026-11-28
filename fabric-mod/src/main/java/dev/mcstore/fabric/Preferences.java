package dev.mcstore.fabric;

import com.google.gson.*;
import java.io.IOException;
import java.nio.file.*;

/** Small local client configuration. Jobs capture the budget when they start. */
public final class Preferences {
    private static Path game, file, output;
    private static volatile int budgetMillis=24;
    private Preferences() {}
    public static void load(Path directory) throws IOException {
        game=directory.toAbsolutePath().normalize(); file=game.resolve("config/mcstore.json"); output=defaultOutput();
        if(!Files.exists(file)) return;
        try {
            if(Files.size(file)>16384) throw new IOException("MCStore设置文件过大");
            JsonObject json=JsonParser.parseString(Files.readString(file)).getAsJsonObject();
            if(json.has("export_directory")) output=Path.of(json.get("export_directory").getAsString()).toAbsolutePath().normalize();
            if(json.has("transfer_budget_ms")) budgetMillis=validatedBudget(json.get("transfer_budget_ms").getAsInt());
        } catch(RuntimeException error) { throw new IOException("MCStore设置文件损坏",error); }
    }
    private static int validatedBudget(int value) { return value==10||value==24||value==40?value:24; }
    public static Path defaultOutput() { return game.resolve("mcstore/exports"); }
    public static Path output() { return output; }
    public static int budgetMillis() { return budgetMillis; }
    public static String speedName() { return budgetMillis==10?"流畅":budgetMillis==40?"极速":"高速"; }
    public static void setOutput(Path directory) throws IOException {
        Path next=directory.toAbsolutePath().normalize(); save(next,budgetMillis); output=next;
    }
    public static void cycleSpeed() throws IOException {
        int next=budgetMillis==10?24:budgetMillis==24?40:10; save(output,next); budgetMillis=next;
    }
    private static void save(Path directory,int budget) throws IOException {
        Files.createDirectories(file.getParent());
        JsonObject json=new JsonObject(); json.addProperty("export_directory",directory.toString()); json.addProperty("transfer_budget_ms",budget);
        Path temporary=Files.createTempFile(file.getParent(),"mcstore-", ".tmp");
        try {
            Files.writeString(temporary,new GsonBuilder().setPrettyPrinting().create().toJson(json));
            Files.move(temporary,file,StandardCopyOption.REPLACE_EXISTING,StandardCopyOption.ATOMIC_MOVE);
        } finally { Files.deleteIfExists(temporary); }
    }
}
