"""Read-only package bootstrap; no untrusted environment imports."""
from pathlib import Path
import sys

root = Path(__file__).resolve().parent
sys.path[:0] = [str(root), str(root / "packages")]

if sys.argv[1:] == ["--check"]:
    import app.main
    import app.ssh
    import uvicorn
    print("Packaged imports verified.")
elif not sys.argv[1:]:
    from app.sidecar import main
    raise SystemExit(main())
else:
    raise SystemExit(2)
