"""Double-click to open MCStore, without a console window."""
import traceback
from pathlib import Path

try:
    from mcstore.gui import main
    main()
except Exception:
    import tkinter as tk
    from tkinter import messagebox
    details = traceback.format_exc()
    log = Path(__file__).with_name("startup-error.log")
    log.write_text(details, encoding="utf-8")
    root = tk.Tk()
    root.withdraw()
    messagebox.showerror("MCStore 启动失败", f"详细错误已写入：{log}\n\n{details[-2000:]}")
    root.destroy()
