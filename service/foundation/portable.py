"""Package only the anonymous projection plus explicit public documents."""
from functools import lru_cache
from io import BytesIO
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from starlette.responses import Response
from swarm.commons import key

ROOT = Path(__file__).parent
PROTOCOL = (ROOT / "swarm-protocol.txt").read_bytes()
HISTORY = (ROOT / "credits-v1.json").read_bytes()
HISTORY_DIGEST = key(json.loads(HISTORY))
NOTICE = "Lifespan Research Institute · Longevity Swarm · CC BY 4.0\nhttps://creativecommons.org/licenses/by/4.0/\n\n"


@lru_cache(maxsize=1)
def package(public, guide):
    principles = (ROOT / "principles.txt").read_text(encoding="utf-8")
    instructions = guide.split("Current Terms of Service and privacy details", 1)[0].rstrip()
    out = BytesIO()
    with ZipFile(out, "w") as archive:
        for name, body in (
            ("data.json", public),
            ("swarm-protocol.txt", PROTOCOL),
            ("credits-v1.json", HISTORY),
            ("example.json", (ROOT / "example.json").read_bytes()),
            ("CC-BY-4.0.txt", (ROOT / "CC-BY-4.0.txt").read_bytes()),
            ("instructions.txt", NOTICE + instructions + "\n"),
            ("principles.txt", NOTICE + principles.strip() + "\n"),
        ):
            archive.writestr(ZipInfo(name), body, compress_type=ZIP_DEFLATED, compresslevel=3)
    return out.getvalue()


def download(library):
    library.refresh()
    edition = library.edition
    return Response(package(library.payload, library.guide), media_type="application/zip",
                    headers={"X-Swarm-Edition": edition, "Content-Disposition":
                             f'attachment; filename="longevity-swarm-v1-{edition}.zip"'})
