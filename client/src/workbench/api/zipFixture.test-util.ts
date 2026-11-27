// #1197 test helper: a small stored zip built in memory, to test the browser zip reader without a binary fixture.
/** A stored (uncompressed) zip; `size` overrides the size recorded in the central directory, `method` the compression
 *  method it records (#1214: a method the browser cannot unzip). */
export function makeZip(entries: { path: string; data?: string; size?: number; method?: number }[], name = "docs.zip"): File {
  const enc = new TextEncoder();
  const parts: Uint8Array[] = [], dir: Uint8Array[] = [];
  let offset = 0;
  for (const e of entries) {
    const path = enc.encode(e.path), data = enc.encode(e.data ?? ""), size = e.size ?? data.length;
    const local = new DataView(new ArrayBuffer(30));
    local.setUint32(0, 0x04034b50, true); local.setUint16(4, 20, true); local.setUint16(8, 0x0800, true);
    local.setUint32(18, size, true); local.setUint32(22, size, true); local.setUint16(26, path.length, true);
    const central = new DataView(new ArrayBuffer(46));
    central.setUint32(0, 0x02014b50, true); central.setUint16(6, 20, true); central.setUint16(8, 0x0800, true);
    central.setUint32(20, size, true); central.setUint32(24, size, true); central.setUint16(28, path.length, true);
    central.setUint16(10, e.method ?? 0, true); central.setUint32(42, offset, true);
    parts.push(new Uint8Array(local.buffer), path, data);
    dir.push(new Uint8Array(central.buffer), path);
    offset += 30 + path.length + data.length;
  }
  const dirSize = dir.reduce((n, d) => n + d.length, 0);
  const end = new DataView(new ArrayBuffer(22));
  end.setUint32(0, 0x06054b50, true); end.setUint16(8, entries.length, true); end.setUint16(10, entries.length, true);
  end.setUint32(12, dirSize, true); end.setUint32(16, offset, true);
  return new File([...parts, ...dir, new Uint8Array(end.buffer)] as BlobPart[], name, { type: "application/zip" });
}
