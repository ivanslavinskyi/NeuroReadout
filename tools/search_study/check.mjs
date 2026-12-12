// npm install --ignore-scripts --no-audit --no-fund @electric-sql/pglite@0.6.3 @electric-sql/pglite-pgvector@0.1.3
// node check.mjs <directory> [repetitions] [dimensions] > pgvector.json
// The directory contains ids.json, docs.f32 and queries.f32 (row-major, little endian).
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { PGlite } from '@electric-sql/pglite'
import { vector } from '@electric-sql/pglite-pgvector'

const [dir, repeats = '3', dimensions = '384'] = process.argv.slice(2)
const n = Number(repeats), dim = Number(dimensions), width = 4 * dim
if (!dir || !Number.isSafeInteger(n) || n < 1 || !Number.isSafeInteger(dim) || dim < 1 || dim > 16000)
  throw new Error('Expected directory, positive repetitions and vector dimension (1–16000)')
const ids = JSON.parse(readFileSync(join(dir, 'ids.json'), 'utf8'))
const docs = readFileSync(join(dir, 'docs.f32'))
const queries = readFileSync(join(dir, 'queries.f32'))
if (!Array.isArray(ids) || !ids.length || ids.length * width !== docs.length ||
    ids.some(id => !Number.isSafeInteger(id) || id < 1 || id > 2147483647) ||
    !queries.length || queries.length % width)
  throw new Error('Inconsistent input sizes or article IDs')
for (const matrix of [docs, queries]) {
  for (let i = 0; i < matrix.length; i += width) {
    let norm2 = 0
    for (let j = i; j < i + width; j += 4) norm2 += matrix.readFloatLE(j) ** 2
    if (!Number.isFinite(norm2) || norm2 <= 0) throw new Error('Invalid cosine vector')
  }
}

// PostgreSQL binary COPY, with (int4, vector) per record. Both fields use network byte order.
function batch(start, end) {
  const data = Buffer.alloc(19 + (end - start) * (18 + width) + 2)
  data.write('PGCOPY\n\xff\r\n\0', 'latin1')
  let offset = 19
  for (let i = start; i < end; i++) {
    offset = data.writeInt16BE(2, offset)
    offset = data.writeInt32BE(4, offset)
    offset = data.writeInt32BE(ids[i], offset)
    offset = data.writeInt32BE(width + 4, offset)
    offset = data.writeInt16BE(dim, offset)
    offset = data.writeInt16BE(0, offset)
    docs.copy(data, offset, i * width, (i + 1) * width)
    data.subarray(offset, offset + width).swap32()
    offset += width
  }
  data.writeInt16BE(-1, offset)
  return new Blob([data])
}

const db = await PGlite.create('memory://', { extensions: { vector } })
try {
  await db.exec(`CREATE EXTENSION vector;
    CREATE TABLE docs (id int PRIMARY KEY, embedding vector(${dim}) NOT NULL)`)
  const start = performance.now()
  for (let i = 0; i < ids.length; i += 2048) {
    const blob = batch(i, Math.min(i + 2048, ids.length))
    await db.query("COPY docs FROM '/dev/blob' WITH (FORMAT binary)", [], { blob })
  }
  await db.exec('ANALYZE docs')
  const load_ms = performance.now() - start
  const [info] = (await db.query(`SELECT version() AS postgres, extversion AS pgvector,
    (SELECT count(*)::int FROM docs) AS documents, pg_table_size('docs') AS table_bytes
    FROM pg_extension WHERE extname = 'vector'`)).rows
  if (info.documents !== ids.length) throw new Error('Incomplete data load')
  const sql = 'SELECT id, embedding <=> $1::vector AS distance FROM docs ORDER BY distance, id DESC LIMIT 50'
  const input = Array.from({ length: queries.length / width }, (_, i) =>
    JSON.stringify(Array.from({ length: dim }, (_, j) => queries.readFloatLE(i * width + j * 4))))
  const plan = (await db.query('EXPLAIN ' + sql, [input[0]])).rows.map(row =>
    row['QUERY PLAN'].replace(/'\[[^']+\]'::vector/g, '$1::vector'))
  for (const q of input.slice(0, 3)) await db.query(sql, [q])
  const results = [], timings = []
  for (let r = 0; r < n; r++) {
    for (const [index, q] of input.entries()) {
      const t0 = performance.now()
      const { rows } = await db.query(sql, [q])
      timings.push(performance.now() - t0)
      if (!r) results.push({ index, ids: rows.map(row => row.id), distances: rows.map(row => row.distance) })
      else if (rows.some((row, k) => row.id !== results[index].ids[k])) throw new Error('Unstable ranking')
    }
  }
  timings.sort((a, b) => a - b)
  const pct = p => timings[Math.ceil(p * timings.length) - 1]
  console.log(JSON.stringify({ ...info, node: process.version, dimensions: dim, load_ms, sql, plan,
    warmup: Math.min(3, input.length), repetitions: n, queries: input.length, samples: timings.length,
    p50_ms: pct(0.5), p95_ms: pct(0.95), results }, null, 2))
} finally {
  await db.close()
}
