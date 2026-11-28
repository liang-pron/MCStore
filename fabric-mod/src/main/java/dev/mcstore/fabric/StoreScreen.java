package dev.mcstore.fabric;

import net.minecraft.client.gui.GuiGraphicsExtractor;
import net.minecraft.client.gui.components.Button;
import net.minecraft.client.gui.screens.Screen;
import net.minecraft.network.chat.Component;

public final class StoreScreen extends Screen {
    private int page, seenRevision = -1; private boolean refreshed;
    private Button choose, refresh, cancel, settings;
    private final java.util.Map<Button, WorldStore.Entry> exports = new java.util.HashMap<>();
    public StoreScreen() { super(Component.literal("MCStore · 方块文件存储")); }
    private int left() { return Math.max(16, (width - 500) / 2); }
    private int panelWidth() { return Math.min(500, width - 32); }
    private int pageSize() { return Math.max(1, (height - 185) / 38); }
    @Override protected void init() {
        int x = left(), w = panelWidth();
        exports.clear();
        choose = addRenderableWidget(Button.builder(Component.literal("选择文件存入"), button -> MCStoreClient.chooseFile()).bounds(x, 42, Math.max(100, w / 2 - 4), 20).build());
        refresh = addRenderableWidget(Button.builder(Component.literal("刷新/发现附近旧文件"), button -> MCStoreClient.refresh()).bounds(x + w / 2 + 4, 42, w / 2 - 4, 20).build());
        int size = pageSize(); int pages = Math.max(1, (MCStoreClient.entries.size() + size - 1) / size); page = Math.min(page, pages - 1);
        for (int row = 0; row < size && page * size + row < MCStoreClient.entries.size(); row++) {
            WorldStore.Entry entry = MCStoreClient.entries.get(page * size + row);
            Button export = addRenderableWidget(Button.builder(Component.literal("取回"), button -> MCStoreClient.export(entry)).bounds(x + w - 54, 78 + row * 38, 54, 20).build());
            export.active = !MCStoreClient.busy && entry.status().equals("complete");
            exports.put(export, entry);
        }
        int bottom = height - 27;
        addRenderableWidget(Button.builder(Component.literal("<"), button -> { page = Math.max(0, page - 1); rebuildWidgets(); }).bounds(x, bottom, 26, 20).build());
        addRenderableWidget(Button.builder(Component.literal(">"), button -> { if ((page + 1) * size < MCStoreClient.entries.size()) page++; rebuildWidgets(); }).bounds(x + 30, bottom, 26, 20).build());
        int small=w<340?50:68,folder=w<340?76:110;
        settings=addRenderableWidget(Button.builder(Component.literal("设置"),button->minecraft.setScreenAndShow(new SettingsScreen())).bounds(x+62,bottom,small,20).build());
        cancel = addRenderableWidget(Button.builder(Component.literal("取消"), button -> MCStoreClient.cancel()).bounds(x+66+small,bottom,small,20).build());
        addRenderableWidget(Button.builder(Component.literal(w<340?"取回目录":"打开取回目录"), button -> MCStoreClient.openOutput()).bounds(x+w-folder,bottom,folder,20).build());
        seenRevision = MCStoreClient.revision;
        if (!refreshed) { refreshed = true; MCStoreClient.refresh(); }
    }
    @Override public void tick() {
        if (seenRevision != MCStoreClient.revision) rebuildWidgets();
        choose.active = !MCStoreClient.busy && MCStoreClient.available(); refresh.active = !MCStoreClient.busy && MCStoreClient.available();
        cancel.active = MCStoreClient.busy;
        settings.active=!MCStoreClient.busy;
        exports.forEach((button, entry) -> button.active = !MCStoreClient.busy && MCStoreClient.available() && entry.status().equals("complete"));
    }
    @Override public boolean isPauseScreen() { return false; }
    @Override public void extractRenderState(GuiGraphicsExtractor graphics, int mouseX, int mouseY, float delta) {
        int x = left(), w = panelWidth();
        graphics.fill(x - 9, 8, x + w + 9, height - 6, 0x98141822);
        graphics.fill(x-9,8,x+w+9,9,0x70B8C9EB);
        graphics.centeredText(font, title, width / 2, 15, 0xFFFFFFFF);
        graphics.centeredText(font, "1024 状态 · 无方块实体 · "+MCStoreClient.openKeyName()+" 打开 · "+Preferences.speedName(), width / 2, 29, 0xFFBACBE5);
        int size = pageSize();
        for (int row = 0; row < size && page * size + row < MCStoreClient.entries.size(); row++) {
            WorldStore.Entry entry = MCStoreClient.entries.get(page * size + row); int y = 78 + row * 38;
            graphics.text(font, font.plainSubstrByWidth(entry.name(), Math.max(30, w - 65)), x, y + 1, 0xFFFFFFFF);
            graphics.text(font, entry.id() + " · " + entry.x() + "," + entry.y() + "," + entry.z(), x, y + 13, 0xFFB5BFB7);
            graphics.text(font, entry.status().equals("complete") ? "已保存 · " + entry.size() + "字节" : "未完成，已放置的方块会保留", x, y + 25, entry.status().equals("complete") ? 0xFF8EDB9F : 0xFFFFC67A);
        }
        int y = height - 96;
        var lines=font.split(Component.literal(MCStoreClient.message),w);
        for(int i=0;i<Math.min(2,lines.size());i++) graphics.text(font,lines.get(i),x,y+i*9,0xFFEEEEEE);
        graphics.text(font,font.plainSubstrByWidth("取回目录："+MCStoreClient.outputDirectory(),w),x,height-49,0xFFBACBE5);
        if (MCStoreClient.busy) {
            graphics.fill(x, height - 68, x + w, height - 64, 0x80526580);
            graphics.fill(x, height - 68, x + (int) ((long) w * MCStoreClient.completed / Math.max(1, MCStoreClient.total)), height - 64, 0xFF88B9F0);
        }
        super.extractRenderState(graphics, mouseX, mouseY, delta);
    }
}
