"""The checks name the actual tested products and exercise one boundary each."""
def test_sqlite_engine(traceatlas_check):
    traceatlas_check.sqlite_engine()


def test_traceatlas_ui(traceatlas_check):
    traceatlas_check.traceatlas_ui()
