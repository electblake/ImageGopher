from PyInstaller.utils.hooks import collect_data_files, copy_metadata


icon = "assets/ImageGopher-mascot.ico"
gui = Analysis(["windows/gui.py"], pathex=[SPECPATH],
               datas=collect_data_files("qt_themes") + [(icon, "assets")])
worker = Analysis(["windows/worker.py"], pathex=[SPECPATH], datas=copy_metadata("imagegopher"))

app = EXE(PYZ(gui.pure), gui.scripts, [], exclude_binaries=True,
          name="ImageGopher", console=False, icon=icon)
# QProcess uses the worker's stdin and stdout for job commands and events.
helper = EXE(PYZ(worker.pure), worker.scripts, [("X utf8", None, "OPTION")],
             exclude_binaries=True, name="ImageGopherWorker", console=True)

COLLECT(app, helper, gui.binaries, worker.binaries, gui.datas, worker.datas,
        name="ImageGopher", upx=False)
