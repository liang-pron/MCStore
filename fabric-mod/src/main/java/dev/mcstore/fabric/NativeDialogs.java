package dev.mcstore.fabric;

import java.util.*;
import java.util.concurrent.atomic.AtomicReference;
import java.util.function.Consumer;
import org.lwjgl.sdl.*;
import org.lwjgl.system.MemoryUtil;

/** SDL invokes asynchronously on native threads. Keep callback trampolines valid until process exit. */
public final class NativeDialogs {
    public record Result(String path,String error) {}
    private static final List<SDL_DialogFileCallback> CALLBACKS=new ArrayList<>();
    private NativeDialogs() {}
    public static void open(boolean folder,long window,String initial,Consumer<Result> action) {
        AtomicReference<Consumer<Result>> pending=new AtomicReference<>(action);
        SDL_DialogFileCallback callback=SDL_DialogFileCallback.create((userdata,filelist,filter)->{
            String path=null,error=null;
            try {
                if(filelist==MemoryUtil.NULL) error=SDLError.SDL_GetError();
                else if(MemoryUtil.memGetAddress(filelist)!=MemoryUtil.NULL) path=MemoryUtil.memUTF8(MemoryUtil.memGetAddress(filelist));
            } catch(RuntimeException problem) { error=problem.getMessage(); }
            Consumer<Result> handler=pending.getAndSet(null);
            if(handler!=null) handler.accept(new Result(path,error));
        });
        // Do not free a libffi trampoline while SDL could still be returning through it.
        // The retained wrapper holds only a cleared AtomicReference after completion,
        // so it cannot retain a closed world or its server via the original action.
        CALLBACKS.add(callback);
        try {
            if(folder) SDLDialog.SDL_ShowOpenFolderDialog(callback,MemoryUtil.NULL,window,initial,false);
            else SDLDialog.SDL_ShowOpenFileDialog(callback,MemoryUtil.NULL,window,null,initial,false);
        } catch(RuntimeException failure) { pending.set(null); throw failure; }
    }
}
