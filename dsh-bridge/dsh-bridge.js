#!/usr/bin/env node
/*
 * Sylva × DeepSeek Harness 桥接脚本
 * 读取 DSH 的会话日志（~/.dsh/sessions/**\/session.v*.jsonl.zstd），
 * 归一化成松笺的只读会话镜像，并推送到松笺服务端 /dsh/ingest。
 *
 * 用法：
 *   node dsh-bridge.js --server http://127.0.0.1:8123 --token <账号令牌>
 * 也可以把配置写进 ~/.sylva-bridge.json：
 *   { "server": "http://127.0.0.1:8123", "token": "<账号令牌>" }
 * 可用参数：--root <会话根目录> --interval <毫秒，默认 2000> --once
 * 环境变量：SYLVA_URL / SYLVA_TOKEN / DSH_SESSIONS
 */
'use strict';

const fs = require('fs');
const os = require('os');
const path = require('path');
const zlib = require('zlib');

const ZSTD_MAGIC = 0xFD2FB528;
const HOME = os.homedir();
const MAX_TEXT = 200000;
const MAX_MSGS = 400;

function parseArgs(argv) {
  const out = {};
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === '--once') { out.once = true; continue; }
    if (a.startsWith('--')) {
      const key = a.slice(2);
      const val = argv[i + 1] && !argv[i + 1].startsWith('--') ? argv[++i] : true;
      out[key] = val;
    }
  }
  return out;
}

function readConfig() {
  const args = parseArgs(process.argv.slice(2));
  let fileCfg = {};
  try {
    fileCfg = JSON.parse(fs.readFileSync(path.join(HOME, '.sylva-bridge.json'), 'utf8')) || {};
  } catch (e) { /* 没有配置文件 */ }
  const server = String(args.server || process.env.SYLVA_URL || fileCfg.server || '').replace(/\/+$/, '');
  const token = String(args.token || process.env.SYLVA_TOKEN || fileCfg.token || '');
  const key = String(args.key || process.env.SYLVA_KEY || fileCfg.key || '');
  const root = String(args.root || process.env.DSH_SESSIONS ||
    fileCfg.root || path.join(HOME, '.dsh', 'sessions'));
  const interval = Math.max(500, Number(args.interval || fileCfg.interval || 2000) || 2000);
  return { server, token, key, root, interval, once: !!args.once, dryRun: !!args['dry-run'] };
}

/* 与 DSH 会话持久化一致的 zstd 帧扫描：日志由多个独立帧拼接而成。 */
function scanZstdFrames(buf) {
  const frames = [];
  let off = 0;
  while (off < buf.length) {
    const start = off;
    if (buf.length - off < 4) break;
    if (buf.readUInt32LE(off) !== ZSTD_MAGIC) throw new Error('bad frame magic at ' + off);
    off += 4;
    if (off >= buf.length) break;
    const desc = buf.readUInt8(off++);
    if ((desc & 0x18) !== 0) throw new Error('reserved frame-header bit');
    const csf = desc >>> 6;
    const single = (desc & 0x20) !== 0;
    const checksum = (desc & 0x04) !== 0;
    const dictFlag = desc & 0x03;
    const dictBytes = dictFlag === 3 ? 4 : dictFlag;
    const contentBytes = csf === 0 ? (single ? 1 : 0) : (1 << csf);
    const headerRest = (single ? 0 : 1) + dictBytes + contentBytes;
    if (buf.length - off < headerRest) break;
    off += headerRest;
    let torn = false;
    for (;;) {
      if (buf.length - off < 3) { torn = true; break; }
      const bh = buf.readUIntLE(off, 3);
      off += 3;
      const last = (bh & 1) !== 0;
      const type = (bh >>> 1) & 0x03;
      const size = bh >>> 3;
      const payload = type === 1 ? 1 : size;
      if (buf.length - off < payload) { torn = true; break; }
      off += payload;
      if (last) break;
    }
    if (torn) break;
    if (checksum) {
      if (buf.length - off < 4) break;
      off += 4;
    }
    frames.push([start, off]);
  }
  return frames;
}

function readSessionFile(file) {
  const buf = fs.readFileSync(file);
  if (!/\.zstd$/i.test(file)) return buf.toString('utf8');
  if (typeof zlib.zstdDecompressSync !== 'function') {
    throw new Error('当前 Node 不支持 zstd，请使用 Node 22.15+ / 24，或 DSH 自带的运行时');
  }
  let text = '';
  for (const [a, b] of scanZstdFrames(buf)) {
    try {
      text += zlib.zstdDecompressSync(buf.subarray(a, b)).toString('utf8');
    } catch (e) { /* 忽略损坏的单个帧，其余帧继续读取 */ }
  }
  return text;
}

function blocksText(content) {
  if (typeof content === 'string') return content;
  if (!Array.isArray(content)) return '';
  return content
    .filter((b) => b && b.type === 'text' && typeof b.text === 'string')
    .map((b) => b.text)
    .join('\n');
}

function shortLabel(s) {
  return String(s || '').replace(/\s+/g, ' ').trim().slice(0, 160);
}

function addMsg(rec, role, text, t) {
  if (!text) return;
  text = String(text).slice(0, MAX_TEXT);
  const last = rec.msgs[rec.msgs.length - 1];
  if (last && last.role === role && last.t === t && last.text === text) return;
  rec.msgs.push({ role, text, t: Number(t) || 0 });
  if (rec.msgs.length > MAX_MSGS) rec.msgs.splice(0, rec.msgs.length - MAX_MSGS);
}

function parseSessionText(text) {
  const lines = text.split('\n').filter(Boolean);
  let rec = null;
  let openTurn = false;
  let turn = 0;
  for (const line of lines) {
    let ev;
    try { ev = JSON.parse(line); } catch (e) { continue; }
    if (!ev || typeof ev !== 'object') continue;
    if (ev.type === 'session') {
      rec = {
        id: ev.id,
        title: '',
        cwd: ev.cwd || '',
        createdAt: Number(ev.createdAt) || 0,
        updatedAt: Number(ev.createdAt) || 0,
        status: 'idle',
        progress: {},
        model: {},
        msgs: [],
      };
      continue;
    }
    if (!rec) continue;
    const t = Number(ev.time) || 0;
    if (t > rec.updatedAt) rec.updatedAt = t;
    const d = ev.data || {};
    switch (ev.type) {
      case 'session/title':
        if (d.title) rec.title = String(d.title).slice(0, 200);
        break;
      case 'model/selection':
        rec.model = {
          provider: d.provider || '',
          model: d.model || '',
          reasoningEffort: d.reasoningEffort || '',
        };
        break;
      case 'user/message': {
        const srcKind = d.source && d.source.kind;
        if (srcKind && srcKind !== 'user') break;
        addMsg(rec, 'user', blocksText(d.content), t);
        break;
      }
      case 'assistant/message': {
        const textPart = blocksText(d.message && d.message.content);
        if (textPart) addMsg(rec, 'ai', textPart, t);
        if (openTurn && rec.progress.phase !== 'tool' && rec.progress.phase !== 'approval') {
          rec.progress.phase = 'thinking';
        }
        break;
      }
      case 'turn/start':
        openTurn = true;
        turn = Number(d.turn) || 0;
        rec.status = 'running';
        rec.progress = { turn, phase: 'thinking', since: t };
        break;
      case 'turn/end':
        openTurn = false;
        rec.status = (d.reason && d.reason.kind === 'error') ? 'error' : 'idle';
        rec.progress = {};
        break;
      case 'step/start':
        rec.progress = { turn, step: Number(d.step) || 0, phase: 'thinking', since: t };
        break;
      case 'tool/call':
        rec.progress = {
          turn, step: rec.progress.step || 0, phase: 'tool',
          tool: d.name || '', label: shortLabel(d.arguments), since: t,
        };
        break;
      case 'tool/result':
        if (openTurn && rec.progress.phase === 'tool') {
          rec.progress = {
            turn, step: rec.progress.step || 0, phase: 'thinking', since: t,
          };
        }
        break;
      case 'approval/asked':
        rec.progress = {
          turn, step: rec.progress.step || 0, phase: 'approval',
          tool: d.toolName || '', label: shortLabel(d.reason), since: t,
        };
        break;
      case 'approval/decided':
        if (openTurn && rec.progress.phase === 'approval') {
          rec.progress = {
            turn, step: rec.progress.step || 0, phase: 'tool',
            tool: rec.progress.tool || '', label: '', since: t,
          };
        }
        break;
      default:
        break;
    }
  }
  if (!rec) return null;
  if (!rec.title) {
    const first = rec.msgs.find((m) => m.role === 'user');
    rec.title = first ? first.text.replace(/\s+/g, ' ').slice(0, 30) : 'DSH 会话';
  }
  return rec;
}

function findSessionFiles(root) {
  const out = [];
  let projects;
  try { projects = fs.readdirSync(root, { withFileTypes: true }); } catch (e) { return out; }
  for (const p of projects) {
    if (!p.isDirectory()) continue;
    const pdir = path.join(root, p.name);
    let sessions;
    try { sessions = fs.readdirSync(pdir, { withFileTypes: true }); } catch (e) { continue; }
    for (const s of sessions) {
      if (!s.isDirectory()) continue;
      const sdir = path.join(pdir, s.name);
      let files;
      try { files = fs.readdirSync(sdir); } catch (e) { continue; }
      const candidates = files.filter((f) => /^session(?:\.v\d+)?\.jsonl(?:\.zstd)?$/.test(f));
      if (!candidates.length) continue;
      candidates.sort((a, b) => {
        const ver = (f) => { const m = f.match(/\.v(\d+)\./); return m ? Number(m[1]) : 0; };
        return ver(b) - ver(a);
      });
      out.push(path.join(sdir, candidates[0]));
    }
  }
  return out;
}

function loadCache(cacheFile) {
  try { return JSON.parse(fs.readFileSync(cacheFile, 'utf8')) || {}; } catch (e) { return {}; }
}

function saveCache(cacheFile, cache) {
  try { fs.writeFileSync(cacheFile, JSON.stringify(cache)); } catch (e) { /* 缓存写失败不影响同步 */ }
}

async function push(server, token, sessions, key) {
  const headers = {
    'Content-Type': 'application/json',
    'X-Sync-Token': token,
    'ngrok-skip-browser-warning': '1',
  };
  if (key) headers['X-Sylva-Key'] = key;
  const res = await fetch(server + '/dsh/ingest', {
    method: 'POST',
    headers,
    body: JSON.stringify({ sessions }),
  });
  if (!res.ok) {
    const t = await res.text().catch(() => '');
    throw new Error('HTTP ' + res.status + ' ' + t.slice(0, 200));
  }
  return res.json();
}

async function scanAndPush(cfg, cacheFile) {
  const cache = loadCache(cacheFile);
  const files = findSessionFiles(cfg.root);
  const seen = new Set();
  const changed = [];
  for (const file of files) {
    seen.add(file);
    let st;
    try { st = fs.statSync(file); } catch (e) { continue; }
    const old = cache[file];
    if (old && old.mtimeMs === st.mtimeMs && old.size === st.size && old.record) continue;
    try {
      const rec = parseSessionText(readSessionFile(file));
      if (!rec) continue;
      cache[file] = { mtimeMs: st.mtimeMs, size: st.size, record: rec };
      changed.push(rec);
    } catch (e) {
      console.error('[bridge] 读取失败', file, e.message);
    }
  }
  for (const key of Object.keys(cache)) {
    if (!seen.has(key)) delete cache[key];
  }
  if (!changed.length) { saveCache(cacheFile, cache); return; }
  if (cfg.dryRun) {
    for (const s of changed) {
      console.log('[dry-run] ' + s.id + ' | ' + s.status + ' | ' + s.title +
        ' | msgs=' + s.msgs.length + ' | ' + JSON.stringify(s.progress));
    }
    return;
  }
  const r = await push(cfg.server, cfg.token, changed, cfg.key);
  saveCache(cacheFile, cache);
  console.log('[bridge] 推送 ' + changed.length + ' 个会话，服务端 rev=' + r.rev + '，共 ' + r.count);
}

async function main() {
  const cfg = readConfig();
  if (cfg.dryRun) {
    const dryCache = path.join(HOME, '.sylva-bridge-cache-dryrun.json');
    try { fs.unlinkSync(dryCache); } catch (e) { /* 每次试运行都重新解析 */ }
    await scanAndPush({ ...cfg, server: 'http://dry-run', token: 'dry-run' }, dryCache);
    return;
  }
  if (!cfg.server || !cfg.token) {
    console.error('缺少 --server / --token（或环境变量 SYLVA_URL / SYLVA_TOKEN，或 ~/.sylva-bridge.json）');
    process.exit(2);
  }
  if (!fs.existsSync(cfg.root)) {
    console.error('找不到 DSH 会话目录：' + cfg.root);
    process.exit(2);
  }
  const cacheFile = path.join(HOME, '.sylva-bridge-cache.json');
  console.log('[bridge] 会话目录 ' + cfg.root + ' → ' + cfg.server);
  if (cfg.once) {
    await scanAndPush(cfg, cacheFile);
    return;
  }
  let running = false;
  const tick = async () => {
    if (running) return;
    running = true;
    try {
      await scanAndPush(cfg, cacheFile);
    } catch (e) {
      console.error('[bridge] 同步失败：' + (e && e.message ? e.message : e));
    }
    running = false;
  };
  await tick();
  setInterval(tick, cfg.interval);
}

main().catch((e) => {
  console.error(e && e.stack ? e.stack : e);
  process.exit(1);
});
