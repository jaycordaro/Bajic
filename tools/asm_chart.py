"""Run in asm2rtl's Python environment via screenshots.py --asm."""
import sys

sys.path[0] = sys.argv[1]
import asm2rtl

# Use the binding already loaded by the external editor.
QApplication = asm2rtl.QApplication
QMessageBox = asm2rtl.QMessageBox


def failed(parent, title, message, *args):
    raise RuntimeError(f"{title} {message}")


if __name__ == "__main__":
    QMessageBox.warning = QMessageBox.critical = failed
    app = QApplication([])
    chart = asm2rtl.MainWindow()
    chart.resize(950, 780)
    chart.show()
    chart.import_paths([sys.argv[2]], "countdown")
    app.processEvents()
    chart.fit()
    app.processEvents()
    if not chart.grab().save(sys.argv[3]):
        raise RuntimeError("Could not save chart")
