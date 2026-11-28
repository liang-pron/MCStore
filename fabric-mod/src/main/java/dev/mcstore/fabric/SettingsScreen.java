package dev.mcstore.fabric;

import net.minecraft.client.gui.GuiGraphicsExtractor;
import net.minecraft.client.gui.components.Button;
import net.minecraft.client.gui.screens.Screen;
import net.minecraft.network.chat.Component;

public final class SettingsScreen extends Screen {
    private int seen=-1;
    public SettingsScreen() { super(Component.literal("MCStore 设置")); }
    @Override protected void init() {
        int x=Math.max(16,(width-440)/2),w=Math.min(440,width-32);
        addRenderableWidget(Button.builder(Component.literal("选择取回目录…"),button->MCStoreClient.chooseOutput()).bounds(x,100,w/2-4,20).build());
        addRenderableWidget(Button.builder(Component.literal("恢复默认目录"),button->MCStoreClient.defaultOutput()).bounds(x+w/2+4,100,w/2-4,20).build());
        addRenderableWidget(Button.builder(Component.literal("传输速度："+Preferences.speedName()),button->MCStoreClient.cycleSpeed()).bounds(x,132,w,20).build());
        addRenderableWidget(Button.builder(Component.literal("返回文件列表"),button->onClose()).bounds(width/2-90,height-31,180,20).build());
        seen=MCStoreClient.revision;
    }
    @Override public void tick() { if(seen!=MCStoreClient.revision) rebuildWidgets(); }
    @Override public boolean isPauseScreen() { return false; }
    @Override public void onClose() { minecraft.setScreenAndShow(new StoreScreen()); }
    @Override public void extractRenderState(GuiGraphicsExtractor graphics,int mouseX,int mouseY,float delta) {
        int x=Math.max(16,(width-440)/2),w=Math.min(440,width-32);
        graphics.fill(x-10,12,x+w+10,height-10,0xA0141822);
        graphics.centeredText(font,title,width/2,23,0xFFFFFFFF);
        graphics.text(font,"文件取回后保存到：",x,44,0xFFCCD5E5);
        var path=font.split(Component.literal(MCStoreClient.outputDirectory().toString()),w);
        for(int i=0;i<Math.min(4,path.size());i++) graphics.text(font,path.get(i),x,58+i*9,0xFFFFFFFF);
        graphics.textWithWordWrap(font,Component.literal("高速为默认档；极速占用更多运算时间，流畅档减少游戏卡顿。"),x,158,w,0xFFB6C2D8);
        graphics.textWithWordWrap(font,Component.literal("面板按键："+MCStoreClient.openKeyName()+"，可在选项 → 控制 → 按键绑定中修改。"),x,182,w,0xFFB6C2D8);
        super.extractRenderState(graphics,mouseX,mouseY,delta);
    }
}
