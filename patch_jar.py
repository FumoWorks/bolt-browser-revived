#!/usr/bin/env python3
"""
Clean JVM constant-pool patcher for Bolt Browser 2.52 J2ME JAR.
Replaces the hardcoded server hostname and ports in .class CONSTANT_Utf8 entries
with exact length updates, preserving 100% valid J2ME bytecode.
"""
import argparse
import io
import struct
import zipfile


def patch_class_utf8(data: bytes, replacements: dict[str, str]) -> tuple[bytes, int]:
    """Parse a JVM .class constant pool and replace matching CONSTANT_Utf8 strings."""
    if len(data) < 10 or data[:4] != b"\xCA\xFE\xBA\xBE":
        return data, 0

    buf = io.BytesIO(data)
    header = buf.read(8)  # magic (4) + minor (2) + major (2)
    (cp_count,) = struct.unpack(">H", buf.read(2))

    out = io.BytesIO()
    out.write(header)
    out.write(struct.pack(">H", cp_count))

    count = 0
    i = 1
    while i < cp_count:
        tag_b = buf.read(1)
        if not tag_b:
            break
        tag = tag_b[0]
        out.write(tag_b)

        if tag == 1:  # CONSTANT_Utf8
            (length,) = struct.unpack(">H", buf.read(2))
            raw = buf.read(length)
            try:
                s = raw.decode("utf-8")
            except UnicodeDecodeError:
                s = None
            if s is not None:
                new_s = s
                for old, new in replacements.items():
                    if old in new_s:
                        new_s = new_s.replace(old, new)
                if new_s != s:
                    raw = new_s.encode("utf-8")
                    count += 1
            out.write(struct.pack(">H", len(raw)))
            out.write(raw)
        elif tag in (3, 4):  # Integer, Float
            out.write(buf.read(4))
        elif tag in (5, 6):  # Long, Double (takes 2 CP slots)
            out.write(buf.read(8))
            i += 1
        elif tag in (7, 8, 16):  # Class, String, MethodType
            out.write(buf.read(2))
        elif tag in (9, 10, 11, 12, 18):  # Fieldref, Methodref, InterfaceMethodref, NameAndType, InvokeDynamic
            out.write(buf.read(4))
        elif tag == 15:  # MethodHandle
            out.write(buf.read(3))
        else:
            raise ValueError(f"Unknown constant pool tag {tag} at entry {i}")
        i += 1

    # Copy remainder of class file verbatim
    out.write(buf.read())
    return out.getvalue(), count


def main():
    parser = argparse.ArgumentParser(description="Patch Bolt Browser 2.52 JAR to point to a custom server.")
    parser.add_argument("--input", default="bolt_browser_2.52.jar", help="Input JAR path")
    parser.add_argument("--output", default="bolt_browser_2.52_local.jar", help="Output patched JAR path")
    parser.add_argument("--host", default="127.0.0.1", help="Target Bolt server host/IP")
    parser.add_argument("--socket-port", type=int, default=1080, help="Socket mode port (default 1080)")
    parser.add_argument("--http-port", type=int, default=8080, help="HTTP mode port (default 8080)")
    args = parser.parse_args()

    replacements = {
        "useng1.boltbrowser.com": args.host,
        "usx1.boltbrowser.com": f"{args.host}:{args.http_port}",
        ":1080": f":{args.socket_port}",
        ":80/cgi-bin/": f":{args.http_port}/cgi-bin/",
        ":443/cgi-bin/": f":{args.http_port}/cgi-bin/",
        "https://": "http://",
    }
    # Don't clobber https:// globally (only needed if HTTPS mode is used, wait: keep https:// for display/URLs!)
    del replacements["https://"]

    total_patches = 0
    with zipfile.ZipFile(args.input, "r") as zin, zipfile.ZipFile(args.output, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename.endswith(".class"):
                cls_repls = dict(replacements)
                # Force all proxy transport in p.class to plain HTTP (never TLS/HTTPS to our proxy!)
                if item.filename == "p.class":
                    cls_repls["https://"] = "http://"
                data, n = patch_class_utf8(data, cls_repls)
                if n:
                    print(f"  Patched {item.filename}: {n} constant(s)")
                    total_patches += n
            elif item.filename == "META-INF/MANIFEST.MF":
                # Keep manifest clean (strip Install-Notify dead URL)
                text = data.decode("utf-8", errors="ignore")
                text = text.replace("BOLT fujel.xtgem.com", "BOLT Revived")
                data = text.encode("utf-8")
            zout.writestr(item, data)

    print(f"Done! Wrote {args.output} ({total_patches} total constant-pool replacements).")

    # Also generate matching .jad descriptor (needed for MicroEmulator and real J2ME phones)
    import os
    jar_size = os.path.getsize(args.output)
    jar_basename = os.path.basename(args.output)
    jad_path = os.path.splitext(args.output)[0] + ".jad"
    jad_content = (
        "MIDlet-1: BOLT, /icon.png, THJava\n"
        "MIDlet-Name: BOLT Revived\n"
        "MIDlet-Vendor: Bitstream Inc.\n"
        "MIDlet-Version: 2.52\n"
        "MIDlet-Description: BOLT Java Browser (Revived)\n"
        "MIDlet-Icon: icon.png\n"
        "MicroEdition-Configuration: CLDC-1.0\n"
        "MicroEdition-Profile: MIDP-2.0\n"
        f"MIDlet-Jar-URL: {jar_basename}\n"
        f"MIDlet-Jar-Size: {jar_size}\n"
    )
    with open(jad_path, "w", encoding="utf-8", newline="\r\n") as jf:
        jf.write(jad_content)
    print(f"Wrote {jad_path} (MIDlet-Jar-Size: {jar_size}).")


if __name__ == "__main__":
    main()
