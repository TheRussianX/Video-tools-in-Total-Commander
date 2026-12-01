import sys
import os
import tempfile
import subprocess

# Verifică dacă aceasta este calea ta către Avidemux
AVIDEMUX_PATH = r"d:\Portable x64\Avidemux\avidemux.exe"

# Preluăm fișierele trimise de Total Commander și le sortăm alfabetic
files = sorted(sys.argv[1:])

if not files:
    sys.exit()

# Funcție care verifică în Python dacă fișierul MP4 are sunet PCM (Big Endian 'twos' sau Little Endian 'sowt'/'lpcm')
def has_pcm_audio(filepath):
    try:
        file_size = os.path.getsize(filepath)
        with open(filepath, "rb") as f:
            # Citim primii 256 KB (suficient dacă atomul 'moov' este la început)
            head_data = f.read(262144)
            # Citim și ultimii 256 KB (camerele Sony pun adesea atomul 'moov' la sfârșitul fișierului MP4)
            tail_data = b""
            if file_size > 262144:
                f.seek(max(0, file_size - 262144))
                tail_data = f.read(262144)
            combined = head_data + tail_data
            return any(tag in combined for tag in (b"twos", b"sowt", b"lpcm", b"in24", b"in32"))
    except Exception:
        return False

# Determinăm folderul sursă din primul fișier și construim calea pentru _combined.mp4
source_dir = os.path.dirname(os.path.abspath(files[0]))
output_file = os.path.join(source_dir, "_combined.mp4").replace("\\", "/")

# Normalizăm slash-urile pentru TinyPy ("/" în loc de "\")
files_clean = [os.path.abspath(f).replace("\\", "/") for f in files]

# Verificăm dacă primul clip conține sunet PCM
is_pcm = has_pcm_audio(files[0])

# Construim scriptul TinyPy
script_lines = [
    "#PY  <- Needed to identify #",
    "adm = Avidemux()",
    f'if not adm.loadVideo("{files_clean[0]}"):',
    f'    raise("Cannot load {files_clean[0]}")'
]

for f in files_clean[1:]:
    script_lines.append(f'if not adm.appendVideo("{f}"):')
    script_lines.append(f'    raise("Cannot load {f}")')

# Adăugăm setările de Codec, Muxer și Salvare
script_lines.extend([
    'adm.videoCodec("Copy")',
    'adm.audioClearTracks()',
    'adm.setSourceTrackLanguage(0, "und")',
    'if adm.audioTotalTracksCount() > 0:',
    '    adm.audioAddTrack(0)',
])

if is_pcm:
    # Convertim la FDK_AAC 192 kbps doar dacă s-a detectat PCM
    script_lines.append('    adm.audioCodec(0, "FDK_AAC", "bitrate=192", "afterburner=True", "profile=2", "sbr=False")')
else:
    # Altfel păstrăm Copy
    script_lines.append('    adm.audioCodec(0, "Copy")')

script_lines.extend([
    'adm.setContainer("MP4", "muxerType=0", "optimize=1", "forceAspectRatio=False", "aspectRatio=1", "displayWidth=1280", "rotation=0", "clockfreq=0")',
    f'adm.save("{output_file}")'
])

# Scriem scriptul într-un fișier temporar
temp_py = os.path.join(tempfile.gettempdir(), "tc_avidemux_join.py")
with open(temp_py, "w", encoding="utf-8") as out:
    out.write("\n".join(script_lines))

# Lansăm Avidemux, rulăm scriptul și închidem automat aplicația la final (--quit)
subprocess.Popen([AVIDEMUX_PATH, "--run", temp_py, "--quit"])
