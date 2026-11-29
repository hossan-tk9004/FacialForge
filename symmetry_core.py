"""Deterministic symmetry probe. Standard library only; no AI or Blender access."""
import hashlib
import json
from pathlib import Path
import struct
import zlib
from datetime import datetime, timezone
from uuid import uuid4

VIEW_MAP = {'front': 'front', 'left_45': 'right_45', 'right_45': 'left_45',
            'left_90': 'right_90', 'right_90': 'left_90'}
PNG = b'\x89PNG\r\n\x1a\n'


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def chunk(kind, data):
    return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data) & 0xffffffff)


def decode_png(data):
    if not data.startswith(PNG):
        raise ValueError('この反転テストはPNG画像に対応しています')
    pos, chunks, compressed = 8, [], bytearray()
    while pos < len(data):
        if pos + 12 > len(data):
            raise ValueError('PNGのチャンクが不完全です')
        count = struct.unpack_from('>I', data, pos)[0]
        kind, payload = data[pos+4:pos+8], data[pos+8:pos+8+count]
        if len(payload) != count or pos + 12 + count > len(data):
            raise ValueError('PNGのデータが不完全です')
        crc = struct.unpack_from('>I', data, pos + 8 + count)[0]
        if zlib.crc32(kind + payload) & 0xffffffff != crc:
            raise ValueError('PNGのCRCが一致しません')
        chunks.append((kind, payload))
        if kind == b'IDAT':
            compressed.extend(payload)
        pos += 12 + count
        if kind == b'IEND':
            break
    if not chunks or chunks[0][0] != b'IHDR' or chunks[-1][0] != b'IEND':
        raise ValueError('PNGヘッダが不正です')
    width, height, depth, color, compression, filtering, interlace = struct.unpack('>IIBBBBB', chunks[0][1])
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(color)
    if depth not in (8, 16) or channels is None or (color == 3 and depth != 8) or compression or filtering or interlace:
        raise ValueError('このテストは8/16bit非インターレースPNGに対応しています')
    if any(k in (b'acTL', b'eXIf') for k, _ in chunks):
        raise ValueError('アニメーション・EXIF付きPNGはこのテストでは扱いません')
    pixel = channels * (depth // 8)
    stride = width * pixel
    expected = height * (stride + 1)
    if not width or not height or expected > 256 * 1024 * 1024:
        raise ValueError('PNGのサイズがテストの上限を超えています')
    inflater = zlib.decompressobj()
    raw = inflater.decompress(bytes(compressed), expected + 1)
    if len(raw) != expected or not inflater.eof or inflater.unused_data:
        raise ValueError('PNGの展開サイズが不正です')
    rows, previous = [], bytearray(stride)
    for y in range(height):
        offset = y * (stride + 1)
        mode = raw[offset]
        row = bytearray(raw[offset+1:offset+1+stride])
        if mode not in range(5):
            raise ValueError('PNGのフィルタが不正です')
        if mode == 0:
            rows.append(bytes(row))
            previous = row
            continue
        for x in range(stride):
            a = row[x-pixel] if x >= pixel else 0
            b = previous[x]
            c = previous[x-pixel] if x >= pixel else 0
            if mode == 1:
                predictor = a
            elif mode == 2:
                predictor = b
            elif mode == 3:
                predictor = (a+b) // 2
            elif mode == 4:
                estimate = a + b - c
                distances = (abs(estimate-a), abs(estimate-b), abs(estimate-c))
                predictor = (a, b, c)[distances.index(min(distances))]
            else:
                predictor = 0
            row[x] = (row[x] + predictor) & 255
        rows.append(bytes(row))
        previous = row
    return width, height, pixel, chunks, rows


def flip_png(data):
    width, height, pixel, chunks, rows = decode_png(data)
    flipped = []
    for row in rows:
        output_row = bytearray(len(row))
        for channel_byte in range(pixel):
            output_row[channel_byte::pixel] = row[channel_byte::pixel][::-1]
        flipped.append(b'\0' + output_row)
    raw = b''.join(flipped)
    output, written = bytearray(PNG), False
    for kind, payload in chunks:
        if kind == b'IDAT':
            if not written:
                output.extend(chunk(kind, zlib.compress(raw)))
                written = True
        else:
            output.extend(chunk(kind, payload))
    return bytes(output)


def original_identity(report_path, report):
    origin_path = Path((report.get('regeneration') or {}).get('original_report', report_path)).resolve(strict=True)
    origin = json.loads(origin_path.read_text(encoding='utf-8'))
    refs = origin.get('references', [])
    if len(refs) < 3:
        raise ValueError('対象Neutral付きで生成した画像レポートが必要です')
    return str(Path(refs[2]['source']).resolve().parent).casefold()


def collect_sources(root, anchor_path, saved_reports):
    """Pick the latest per-angle revision for the anchor's pose and character folder."""
    root = Path(root).resolve(strict=True)
    anchor_path = Path(anchor_path).resolve(strict=True)
    if not anchor_path.is_relative_to(root):
        raise ValueError('基準レポートは結果保存先の中から選んでください')
    anchor = json.loads(anchor_path.read_text(encoding='utf-8'))
    pose = (anchor.get('context') or {}).get('pose_id', '')
    if not pose.endswith('Left'):
        raise ValueError('左側の表情（ID末尾がLeft）の生成レポートを指定してください')
    identity = original_identity(anchor_path, anchor)
    sources = {}
    for path, report in saved_reports(root):
        context = report.get('context') or {}
        angle = context.get('angle')
        if context.get('pose_id') != pose or angle not in VIEW_MAP or angle in sources:
            continue
        if original_identity(path, report) != identity:
            continue
        image = Path(report['image_path']).resolve(strict=True)
        if image.parent != path.resolve().parent or sha(image) != report['image_sha256']:
            raise ValueError('左側の生成画像が変更されています: ' + angle)
        sources[angle] = {'report': str(path.resolve()), 'report_sha256': sha(path),
                          'image': str(image), 'image_sha256': sha(image)}
    missing = set(VIEW_MAP) - sources.keys()
    if missing:
        raise ValueError('同じキャラクターの左側表情に不足アングルがあります: ' + ', '.join(sorted(missing)))
    return pose, sources


def create_set(root, anchor, saved_reports):
    pose, sources = collect_sources(root, anchor, saved_reports)
    prepared = {}
    for target, source_angle in VIEW_MAP.items():
        item = sources[source_angle]
        data = Path(item['image']).read_bytes()
        if hashlib.sha256(data).hexdigest() != item['image_sha256']:
            raise ValueError('反転の準備中に元画像が変更されました')
        prepared[target] = (data, flip_png(data))
    folder = Path(root).resolve() / 'symmetry' / (datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S_') + uuid4().hex[:8])
    folder.mkdir(parents=True)
    (folder / 'left_snapshots').mkdir()
    right = pose[:-4] + 'Right'
    report = {'schema_version': 1, 'source_pose': pose, 'target_pose': right,
              'anchor_report': str(Path(anchor).resolve()), 'ai_generation': False,
              'operation': 'horizontal_mirror_with_view_swap', 'review_state': 'pending',
              'symmetry_assumption': 'Character geometry, texture, lighting and background are mirrored. User must review both sides.',
              'images': {}}
    for target, source_angle in VIEW_MAP.items():
        source_data, flipped = prepared[target]
        snapshot = folder / 'left_snapshots' / (source_angle + '.png')
        output = folder / (target + '.png')
        snapshot.write_bytes(source_data)
        output.write_bytes(flipped)
        report['images'][target] = {**sources[source_angle], 'source_angle': source_angle,
                                   'snapshot': str(snapshot), 'path': str(output), 'sha256': sha(output)}
    path = folder / 'symmetry.json'
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    return path, report


def check_set(path, root, saved_reports):
    path = Path(path)
    report = json.loads(path.read_text(encoding='utf-8'))
    if set(report.get('images', {})) != set(VIEW_MAP):
        raise ValueError('反転セットの5アングルが揃っていません')
    _, latest = collect_sources(root, report['anchor_report'], saved_reports)
    stale = []
    for angle, item in report['images'].items():
        source_angle = VIEW_MAP[angle]
        if item['source_angle'] != source_angle:
            raise ValueError('左右のアングル対応が不正です')
        if (latest[source_angle]['image_sha256'] != item['image_sha256']
                or latest[source_angle]['report'] != item['report']
                or sha(item['report']) != item['report_sha256']):
            stale.append(angle)
        if sha(item['path']) != item['sha256'] or sha(item['snapshot']) != item['image_sha256']:
            raise ValueError('保存した反転画像または元画像のコピーが変更されています')
    return report, stale
