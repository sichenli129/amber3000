"""
Shows a red overlay box over the contact panel region.
Adjust left/top/width/height until the box aligns with WeChat's contact list.
"""
import tkinter as tk

REGION = {
    "left":   45,
    "top":    100,
    "width":  160,
    "height": 530,
}

root = tk.Tk()
root.title("Nav区域校准")
root.attributes("-topmost", True)
root.attributes("-alpha", 0.4)
root.overrideredirect(True)

root.geometry(f"{REGION['width']}x{REGION['height']}+{REGION['left']}+{REGION['top']}")

outer = tk.Frame(root, bg="#0000cc")
outer.pack(fill=tk.BOTH, expand=True)

label = tk.Label(
    outer,
    text="【联系人面板】\n点击关闭",
    fg="white", bg="#0000cc",
    font=("Microsoft YaHei UI", 10, "bold"),
    justify=tk.CENTER,
)
label.pack(expand=True)

def close(_=None):
    root.destroy()

for w in (root, outer, label):
    w.bind("<Button-1>", close)
root.bind("<Escape>", close)

print(f"当前区域: left={REGION['left']}, top={REGION['top']}, width={REGION['width']}, height={REGION['height']}")
print("调整 REGION 数值直到蓝框对准联系人列表，按 ESC 或点击关闭。")
root.mainloop()
