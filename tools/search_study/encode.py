"""Encode the local sample with the pinned MiniLM ONNX model. No API calls."""
from hashlib import sha256
import json
from pathlib import Path
import sys
from time import perf_counter

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer


def main(directory, previous_run=None):
    folder = Path(directory)
    for name, digest in [
        ('model.onnx', 'b941bf19f1f1283680f449fa6a7336bb5600bdcd5f84d10ddc5cd72218a0fd21'),
        ('tokenizer.json', 'be50c3628f2bf5bb5e3a7f17b1f74611b2561a3a27eeab05e5aa30f411572037')
    ]:
        if sha256((folder / name).read_bytes()).hexdigest() != digest:
            raise ValueError(f'Unexpected hash for {name}')
    tokenizer = Tokenizer.from_file(str(folder / 'tokenizer.json'))
    tokenizer.enable_truncation(max_length=96)
    tokenizer.enable_padding()
    options = ort.SessionOptions()
    options.intra_op_num_threads = 4
    session = ort.InferenceSession(str(folder / 'model.onnx'), sess_options=options,
                                   providers=['CPUExecutionProvider'])

    def encode(batch):
        tokens = tokenizer.encode_batch(batch)
        mask = np.array([t.attention_mask for t in tokens], dtype=np.int64)
        hidden, = session.run(None, dict(input_ids=np.array([t.ids for t in tokens], dtype=np.int64),
                                         attention_mask=mask, token_type_ids=np.zeros_like(mask)))
        pooled = (hidden * mask[:, :, None].astype(np.float32)).sum(axis=1)
        return pooled / np.linalg.norm(pooled, axis=1, keepdims=True)

    texts = json.loads((folder / 'texts.json').read_text(encoding='utf-8'))
    cases = json.loads((folder / 'cases.json').read_text(encoding='utf-8'))
    # Keep batches deterministic for dynamic quantization. Query inference is single-item.
    encode(['warm up'])
    elapsed = []
    start = perf_counter()
    ids = json.loads((folder / 'ids.json').read_text(encoding='utf-8'))
    output = np.empty((len(ids), 384), dtype='<f4')
    pending = list(range(len(ids)))
    if previous_run:
        previous = Path(previous_run)
        for name in ('model.onnx', 'tokenizer.json'):
            if (folder / name).read_bytes() != (previous / name).read_bytes():
                raise ValueError(f'Cannot reuse vectors with different {name}')
        old_ids = json.loads((previous / 'ids.json').read_text(encoding='utf-8'))
        old_texts = json.loads((previous / 'texts.json').read_text(encoding='utf-8'))
        vectors = np.fromfile(previous / 'docs.f32', dtype='<f4').reshape(len(old_ids), 384)
        lookup = {pair: i for i, pair in enumerate(zip(old_ids, old_texts, strict=True))}
        pending = []
        for i, pair in enumerate(zip(ids, texts, strict=True)):
            if pair in lookup:
                output[i] = vectors[lookup[pair]]
            else:
                pending.append(i)
        # Keep the original batch order for the initial run. Group additions by
        # text length on incremental builds to reduce padding.
        pending.sort(key=lambda i: len(texts[i]))
    for i in range(0, len(pending), 32):
        batch = pending[i:i+32]
        output[batch] = encode([texts[j] for j in batch])
        if i % 2048 == 0:
            print(i, '/', len(pending), round(perf_counter() - start, 2), flush=True)
    output.tofile(folder / 'docs.f32')
    backfill = perf_counter() - start
    with (folder / 'queries.f32').open('wb') as stream:
        for case in cases:
            start = perf_counter()
            vector = encode([case['q']])
            elapsed.append((perf_counter() - start) * 1000)
            vector.astype('<f4').tofile(stream)
    result = dict(backfill_seconds=round(backfill, 2), encoded=len(pending), reused=len(ids)-len(pending),
                  query_ms_p50_p95=np.percentile(elapsed, [50, 95]).round(2).tolist())
    (folder / 'inference.json').write_text(json.dumps(result), encoding='utf-8')
    print(result)


if __name__ == '__main__':
    main(*sys.argv[1:])
