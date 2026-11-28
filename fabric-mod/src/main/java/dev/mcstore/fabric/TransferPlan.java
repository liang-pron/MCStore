package dev.mcstore.fabric;

/** Visit every vertical section of one chunk before moving horizontally. On-disk byte order stays unchanged. */
public final class TransferPlan {
    private TransferPlan() {}
    public static int[] columns(int count,int width,int depth,int height) {
        int[] result=new int[count]; int cursor=0;
        for(int z=0;z<depth;z++) for(int x=0;x<width;x++) for(int y=0;y<height;y++) {
            int index=x+z*width+y*width*depth;
            if(index<count) result[cursor++]=index;
        }
        if(cursor!=count) throw new IllegalArgumentException("文件布局不足");
        return result;
    }
}
