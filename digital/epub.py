import posixpath
import zipfile
from html.parser import HTMLParser
from xml.etree import ElementTree as ET

MAX_XML_BYTES = 1_000_000
MAX_CHAPTER_BYTES = 2_000_000
MAX_TOTAL_BYTES = 8_000_000
MAX_CHAPTERS = 200
MAX_TOTAL_CHARS = 2_000_000


class EpubError(Exception):
    pass


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


class _TextExtractor(HTMLParser):
    SKIP_TAGS = {"script", "style", "head"}
    BLOCK_TAGS = {"p", "div", "br", "li", "h1", "h2", "h3", "h4", "h5", "h6", "tr"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._parts: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP_TAGS:
            self._skip_depth += 1
        elif tag in self.BLOCK_TAGS:
            self._parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP_TAGS:
            self._skip_depth = max(0, self._skip_depth - 1)
        elif tag in self.BLOCK_TAGS:
            self._parts.append("\n")

    def handle_data(self, data):
        if self._skip_depth == 0:
            self._parts.append(data)

    def text(self) -> str:
        lines = [" ".join(line.split()) for line in "".join(self._parts).splitlines()]
        return "\n".join(line for line in lines if line)


def _parse_xml(data: bytes, label: str) -> ET.Element:
    try:
        return ET.fromstring(data)
    except Exception as exc:
        raise EpubError(f"XML {label} tidak valid.") from exc


def _read_limited(archive: zipfile.ZipFile, name: str, max_bytes: int, budget: dict) -> bytes:
    try:
        info = archive.getinfo(name)
    except KeyError as exc:
        raise EpubError(f"Berkas {name} tidak ditemukan.") from exc
    if info.file_size > max_bytes:
        raise EpubError("Ukuran bagian EPUB melebihi batas.")
    with archive.open(info) as handle:
        data = handle.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise EpubError("Ukuran bagian EPUB melebihi batas.")
    budget["bytes"] += len(data)
    if budget["bytes"] > MAX_TOTAL_BYTES:
        raise EpubError("Ukuran total EPUB melebihi batas.")
    return data


def extract_epub_text(file_obj) -> list[str]:
    try:
        with zipfile.ZipFile(file_obj) as archive:
            budget = {"bytes": 0}
            names = set(archive.namelist())
            if "META-INF/container.xml" not in names:
                raise EpubError("container.xml tidak ditemukan.")
            container = _parse_xml(
                _read_limited(archive, "META-INF/container.xml", MAX_XML_BYTES, budget),
                "container",
            )
            rootfile = None
            for elem in container.iter():
                if _local(elem.tag) == "rootfile":
                    rootfile = elem
                    break
            if rootfile is None or not rootfile.attrib.get("full-path"):
                raise EpubError("Rootfile OPF tidak ditemukan.")
            opf_path = posixpath.normpath(rootfile.attrib["full-path"]).lstrip("/")
            if opf_path not in names:
                raise EpubError("Berkas OPF tidak ditemukan.")
            opf = _parse_xml(_read_limited(archive, opf_path, MAX_XML_BYTES, budget), "opf")
            opf_dir = posixpath.dirname(opf_path)
            manifest: dict[str, str] = {}
            for elem in opf.iter():
                if _local(elem.tag) == "item":
                    item_id = elem.attrib.get("id")
                    href = elem.attrib.get("href")
                    if item_id and href:
                        manifest[item_id] = href
            spine_ids: list[str] = []
            for elem in opf.iter():
                if _local(elem.tag) == "itemref":
                    idref = elem.attrib.get("idref")
                    if idref:
                        spine_ids.append(idref)
            if not spine_ids:
                raise EpubError("Spine EPUB kosong.")
            if len(spine_ids) > MAX_CHAPTERS:
                raise EpubError("Jumlah bab EPUB melebihi batas.")
            chapters: list[str] = []
            total_chars = 0
            for idref in spine_ids:
                href = manifest.get(idref)
                if not href:
                    continue
                full_path = (
                    posixpath.normpath(posixpath.join(opf_dir, href))
                    if opf_dir
                    else posixpath.normpath(href)
                ).lstrip("/")
                if full_path not in names:
                    continue
                markup = _read_limited(
                    archive, full_path, MAX_CHAPTER_BYTES, budget
                ).decode("utf-8", errors="replace")
                parser = _TextExtractor()
                parser.feed(markup)
                parser.close()
                text = parser.text()
                total_chars += len(text)
                if total_chars > MAX_TOTAL_CHARS:
                    raise EpubError("Total teks EPUB melebihi batas.")
                if text:
                    chapters.append(text)
            if not chapters:
                raise EpubError("Tidak ada teks yang dapat ditampilkan.")
            return chapters
    except EpubError:
        raise
    except MemoryError:
        raise
    except Exception as exc:
        raise EpubError("Berkas EPUB tidak valid.") from exc
