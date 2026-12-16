import posixpath
import zipfile
from html.parser import HTMLParser
from xml.etree import ElementTree as ET

# Batas ukuran/jumlah untuk mencegah EPUB raksasa atau zip bomb.
MAX_XML_BYTES = 1_000_000
MAX_CHAPTER_BYTES = 2_000_000
MAX_TOTAL_BYTES = 8_000_000
MAX_CHAPTERS = 200
MAX_TOTAL_CHARS = 2_000_000


# Exception untuk semua kegagalan parsing EPUB.
class EpubError(Exception):
    pass


# Ambil nama lokal tag XML tanpa namespace (mis. "{ns}itemref" -> "itemref").
def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


# Parser HTML sederhana yang mengekstrak teks bacaan dari markup bab EPUB.
class _TextExtractor(HTMLParser):
    # Tag yang isinya tidak ditampilkan (script/style/head) dilewati.
    SKIP_TAGS = {"script", "style", "head"}
    # Tag blok dianggap pemisah baris dengan menambah newline.
    BLOCK_TAGS = {"p", "div", "br", "li", "h1", "h2", "h3", "h4", "h5", "h6", "tr"}

    def __init__(self):
        # convert_charrefs=True mengubah entitas HTML (&amp; dll) ke karakter asli.
        super().__init__(convert_charrefs=True)
        # Kedalaman tag yang sedang di-skip (menangani tag skip bersarang).
        self._skip_depth = 0
        # Kumpulan potongan teks hasil ekstraksi.
        self._parts: list[str] = []

    def handle_starttag(self, tag, attrs):
        # Masuk ke tag skip: tambah kedalaman skip.
        if tag in self.SKIP_TAGS:
            self._skip_depth += 1
        # Tag blok: tambahkan newline sebagai pemisah paragraf.
        elif tag in self.BLOCK_TAGS:
            self._parts.append("\n")

    def handle_endtag(self, tag):
        # Keluar dari tag skip: kurangi kedalaman (minimal 0).
        if tag in self.SKIP_TAGS:
            self._skip_depth = max(0, self._skip_depth - 1)
        # Tag blok ditutup: tambahkan newline.
        elif tag in self.BLOCK_TAGS:
            self._parts.append("\n")

    def handle_data(self, data):
        # Ambil teks hanya jika tidak sedang berada di dalam tag skip.
        if self._skip_depth == 0:
            self._parts.append(data)

    def text(self) -> str:
        # Normalisasi spasi tiap baris, lalu buang baris yang kosong.
        lines = [" ".join(line.split()) for line in "".join(self._parts).splitlines()]
        return "\n".join(line for line in lines if line)


# Parse XML dengan penanganan error -> EpubError.
def _parse_xml(data: bytes, label: str) -> ET.Element:
    try:
        return ET.fromstring(data)
    except Exception as exc:
        raise EpubError(f"XML {label} tidak valid.") from exc


# Baca isi salah satu bagian ZIP dengan batas ukuran per bagian dan total (budget).
def _read_limited(archive: zipfile.ZipFile, name: str, max_bytes: int, budget: dict) -> bytes:
    try:
        info = archive.getinfo(name)
    except KeyError as exc:
        raise EpubError(f"Berkas {name} tidak ditemukan.") from exc
    # Tolak cepat jika ukuran deklarasi header sudah melebihi batas.
    if info.file_size > max_bytes:
        raise EpubError("Ukuran bagian EPUB melebihi batas.")
    with archive.open(info) as handle:
        # Baca max_bytes+1 untuk mendeteksi aktual yang melebihi batas (mis. ukuran header palsu).
        data = handle.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise EpubError("Ukuran bagian EPUB melebihi batas.")
    # Akumulasi total byte yang dibaca dan cek batas total.
    budget["bytes"] += len(data)
    if budget["bytes"] > MAX_TOTAL_BYTES:
        raise EpubError("Ukuran total EPUB melebihi batas.")
    return data


# Ekstrak daftar teks per bab dari file EPUB (urutan mengikuti spine).
def extract_epub_text(file_obj) -> list[str]:
    try:
        # EPUB adalah arsip ZIP.
        with zipfile.ZipFile(file_obj) as archive:
            # Budget byte bersama untuk semua bagian yang dibaca.
            budget = {"bytes": 0}
            # Set nama entri di ZIP untuk cek keberadaan cepat.
            names = set(archive.namelist())
            # container.xml wajib ada di EPUB.
            if "META-INF/container.xml" not in names:
                raise EpubError("container.xml tidak ditemukan.")
            # Parse container.xml untuk menemukan path file OPF.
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
            # Normalisasi path OPF dan pastikan tidak keluar dari root (lstrip "/").
            opf_path = posixpath.normpath(rootfile.attrib["full-path"]).lstrip("/")
            if opf_path not in names:
                raise EpubError("Berkas OPF tidak ditemukan.")
            # Parse OPF (metadata + manifest + spine).
            opf = _parse_xml(_read_limited(archive, opf_path, MAX_XML_BYTES, budget), "opf")
            # Folder tempat OPF berada; dipakai untuk resolve href relatif.
            opf_dir = posixpath.dirname(opf_path)
            # Manifest: id item -> href.
            manifest: dict[str, str] = {}
            for elem in opf.iter():
                if _local(elem.tag) == "item":
                    item_id = elem.attrib.get("id")
                    href = elem.attrib.get("href")
                    if item_id and href:
                        manifest[item_id] = href
            # Spine: daftar idref urutan bab yang akan dibaca.
            spine_ids: list[str] = []
            for elem in opf.iter():
                if _local(elem.tag) == "itemref":
                    idref = elem.attrib.get("idref")
                    if idref:
                        spine_ids.append(idref)
            if not spine_ids:
                raise EpubError("Spine EPUB kosong.")
            # Batasi jumlah bab untuk mencegah beban berlebih.
            if len(spine_ids) > MAX_CHAPTERS:
                raise EpubError("Jumlah bab EPUB melebihi batas.")
            chapters: list[str] = []
            total_chars = 0
            for idref in spine_ids:
                href = manifest.get(idref)
                if not href:
                    continue
                # Resolve href terhadap folder OPF, lalu normalkan path.
                full_path = (
                    posixpath.normpath(posixpath.join(opf_dir, href))
                    if opf_dir
                    else posixpath.normpath(href)
                ).lstrip("/")
                # Lewati bab yang berkasnya tidak ada di ZIP.
                if full_path not in names:
                    continue
                # Baca markup bab (dibatasi), decode UTF-8 dengan pengganti bila ada byte rusak.
                markup = _read_limited(
                    archive, full_path, MAX_CHAPTER_BYTES, budget
                ).decode("utf-8", errors="replace")
                # Ekstrak teks polos dari markup HTML bab.
                parser = _TextExtractor()
                parser.feed(markup)
                parser.close()
                text = parser.text()
                # Akumulasi karakter dan cek batas total teks.
                total_chars += len(text)
                if total_chars > MAX_TOTAL_CHARS:
                    raise EpubError("Total teks EPUB melebihi batas.")
                if text:
                    chapters.append(text)
            if not chapters:
                raise EpubError("Tidak ada teks yang dapat ditampilkan.")
            return chapters
    except EpubError:
        # Error EPUB yang memang disengaja diteruskan apa adanya.
        raise
    except MemoryError:
        # Kehabisan memori tidak ditelan menjadi "EPUB tidak valid".
        raise
    except Exception as exc:
        # Error tak terduga lain (zip rusak, dll) dibungkus sebagai EpubError.
        raise EpubError("Berkas EPUB tidak valid.") from exc
