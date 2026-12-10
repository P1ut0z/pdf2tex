"""Windows desktop entry point for PDF conversion."""
import os
import tkinter as tk
from pathlib import Path
from queue import Queue
from threading import Thread
from tkinter import filedialog, messagebox, ttk


class ConverterWindow:
    def __init__(self, root):
        self.root = root
        self.source = tk.StringVar(root)
        self.output = tk.StringVar(root)
        self.status = tk.StringVar(root, "请选择要转换的 PDF。")
        self.output_parent = None
        self.events = Queue()
        self.running = False

        root.title("PDF 转 TeX")
        root.minsize(590, 0)
        root.resizable(True, False)
        root.protocol("WM_DELETE_WINDOW", self.close)
        frame = ttk.Frame(root, padding=22)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(0, weight=1)

        ttk.Label(frame, text="PDF 文件").grid(row=0, column=0, sticky="w")
        ttk.Entry(frame, textvariable=self.source, state="readonly").grid(
            row=1, column=0, sticky="ew", pady=(5, 16))
        self.choose_button = ttk.Button(frame, text="选择 PDF…", command=self.choose_pdf)
        self.choose_button.grid(row=1, column=1, sticky="ew", padx=(12, 0), pady=(5, 16))

        ttk.Label(frame, text="输出目录").grid(row=2, column=0, sticky="w")
        ttk.Entry(frame, textvariable=self.output, state="readonly").grid(
            row=3, column=0, sticky="ew", pady=(5, 18))
        self.folder_button = ttk.Button(frame, text="更改位置…", command=self.choose_folder, state="disabled")
        self.folder_button.grid(row=3, column=1, sticky="ew", padx=(12, 0), pady=(5, 18))

        self.progress = ttk.Progressbar(frame)
        self.progress.grid(row=4, column=0, columnspan=2, sticky="ew")
        ttk.Label(frame, textvariable=self.status).grid(row=5, column=0, columnspan=2, sticky="w", pady=(7, 18))
        self.open_button = ttk.Button(frame, text="打开结果文件夹", command=self.open_result, state="disabled")
        self.open_button.grid(row=6, column=0, sticky="e")
        self.start_button = ttk.Button(frame, text="开始转换", command=self.start, state="disabled")
        self.start_button.grid(row=6, column=1, sticky="ew", padx=(12, 0))
        self.choose_button.focus_set()

    def choose_pdf(self):
        filename = filedialog.askopenfilename(parent=self.root, title="选择 PDF 文件",
                                              filetypes=[("PDF 文件", "*.pdf")])
        if filename:
            source = Path(filename)
            self.source.set(str(source))
            self.output_parent = source.parent
            self.update_destination()
            self.folder_button.state(["!disabled"])
            self.start_button.state(["!disabled"])

    def choose_folder(self):
        folder = filedialog.askdirectory(parent=self.root, title="选择保存位置", initialdir=self.output_parent)
        if folder:
            self.output_parent = Path(folder)
            self.update_destination()

    def update_destination(self):
        name = Path(self.source.get()).stem + "-tex"
        output = self.output_parent / name
        suffix = 2
        while output.exists():
            output = self.output_parent / f"{name}-{suffix}"
            suffix += 1
        self.output.set(str(output))
        self.progress.configure(value=0)
        self.status.set("准备就绪。")
        self.open_button.state(["disabled"])
        return output

    def start(self):
        output = self.update_destination()
        self.running = True
        for button in (self.choose_button, self.folder_button, self.start_button):
            button.state(["disabled"])
        self.status.set("正在打开 PDF…")
        Thread(target=self.convert_file, args=(Path(self.source.get()), output)).start()
        self.root.after(100, self.poll)

    def convert_file(self, source, output):
        def report_progress(completed, total):
            self.events.put(("progress", (completed, total)))

        try:
            from pdf2tex.project import convert

            convert(source, output, 216, "auto", on_progress=report_progress)
        except Exception as error:
            self.events.put(("error", str(error) or type(error).__name__))
        else:
            self.events.put(("success", None))

    def poll(self):
        while not self.events.empty():
            event, data = self.events.get_nowait()
            if event == "progress":
                completed, total = data
                self.progress.configure(value=completed, maximum=total)
                if completed < total:
                    self.status.set(f"正在转换第 {completed + 1} 页，共 {total} 页…")
                else:
                    self.status.set("正在写入 TeX 工程…")
                continue

            self.running = False
            for button in (self.choose_button, self.folder_button, self.start_button):
                button.state(["!disabled"])
            if event == "success":
                self.status.set("转换完成，可打开 main.tex 编辑正文。")
                self.open_button.state(["!disabled"])
            else:
                self.progress.configure(value=0)
                self.status.set("转换失败。")
                messagebox.showerror("转换失败", data, parent=self.root)
        if self.running:
            self.root.after(100, self.poll)

    def open_result(self):
        try:
            os.startfile(self.output.get())
        except OSError as error:
            messagebox.showerror("无法打开输出目录", str(error), parent=self.root)

    def close(self):
        if self.running:
            messagebox.showinfo("正在转换", "请等待当前文件转换完成。", parent=self.root)
        else:
            self.root.destroy()


def main():
    root = tk.Tk()
    ConverterWindow(root)
    root.mainloop()


if __name__ == "__main__":
    main()
