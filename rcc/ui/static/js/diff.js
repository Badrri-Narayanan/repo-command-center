const HUNK_HEADER = /^@@+ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@+ ?(.*)$/;
const LINE_KINDS = { "+": "add", "-": "del", " ": "ctx", "\\": "note" };
const C_ESCAPES = { a: 7, b: 8, t: 9, n: 10, v: 11, f: 12, r: 13, '"': 34, "\\": 92 };

/** Splits unified-diff text (git diff / show / stash show -p) into files, hunks and numbered lines. */
export function parsePatch(text) {
  const files = [];
  let file = null;
  let hunk = null;
  for (const rawLine of (text || "").split("\n")) {
    const line = rawLine.endsWith("\r") ? rawLine.slice(0, -1) : rawLine; // files with CRLF endings keep them in the patch
    if (line.startsWith("diff --git ") || line.startsWith("diff --cc ")) {
      file = newFile(line);
      files.push(file);
      hunk = null;
    } else if (!file) {
      continue;
    } else if (line.startsWith("@@")) {
      hunk = newHunk(line);
      file.hunks.push(hunk);
    } else if (hunk && line) {
      addLine(file, hunk, line);
    } else if (!hunk) {
      readFileHeader(file, line);
    }
  }
  return files;
}

function newFile(line) {
  const quotedAt = line.lastIndexOf(' "b/');
  const plainAt = line.lastIndexOf(" b/");
  let path = line.replace(/^diff --cc /, "");
  if (line.endsWith('"') && quotedAt >= 0) path = unquote(line.slice(quotedAt + 1)).slice(2);
  else if (plainAt >= 0) path = line.slice(plainAt + 3);
  return { path, oldPath: null, status: "M", binary: false, hunks: [], add: 0, del: 0 };
}

/**
 * A file name as git writes it in a patch header: C-quoted with octal UTF-8 bytes when it has unusual characters
 * ("caf\303\251.txt"), and followed by a tab on ---/+++ lines when it contains a space.
 */
export function patchName(text) {
  const name = text.endsWith("\t") ? text.slice(0, -1) : text;
  return name.startsWith('"') && name.endsWith('"') && name.length > 1 ? unquote(name) : name;
}

function unquote(quoted) {
  const bytes = [];
  const body = quoted.slice(1, -1);
  for (let i = 0; i < body.length; i += 1) {
    if (body[i] !== "\\") {
      bytes.push(...new TextEncoder().encode(body[i]));
    } else if (/[0-7]{3}/.test(body.slice(i + 1, i + 4))) {
      bytes.push(parseInt(body.slice(i + 1, i + 4), 8));
      i += 3;
    } else {
      i += 1;
      bytes.push(C_ESCAPES[body[i]] ?? body.charCodeAt(i));
    }
  }
  return new TextDecoder().decode(new Uint8Array(bytes));
}

function readFileHeader(file, line) {
  if (line.startsWith("new file")) file.status = "A";
  else if (line.startsWith("deleted file")) file.status = "D";
  else if (line.startsWith("rename from ")) Object.assign(file, { status: "R", oldPath: patchName(line.slice(12)) });
  else if (line.startsWith("rename to ")) file.path = patchName(line.slice(10));
  else if (line.startsWith("Binary files") || line.startsWith("GIT binary patch")) file.binary = true;
  else if (line.startsWith("+++ ") && patchName(line.slice(4)).startsWith("b/")) file.path = patchName(line.slice(4)).slice(2);
}

function newHunk(line) {
  const match = HUNK_HEADER.exec(line);
  const [oldNo, newNo, context] = match ? [Number(match[1]), Number(match[2]), match[3]] : [0, 0, ""];
  return { header: line, context, oldNo, newNo, lines: [] };
}

function addLine(file, hunk, line) {
  const kind = LINE_KINDS[line[0]] || "ctx";
  const entry = { kind, text: line.slice(1), a: null, b: null };
  if (kind === "del" || kind === "ctx") entry.a = hunk.oldNo++;
  if (kind === "add" || kind === "ctx") entry.b = hunk.newNo++;
  if (kind === "add") file.add += 1;
  if (kind === "del") file.del += 1;
  hunk.lines.push(entry);
}

export const totals = files => files.reduce((sum, f) => ({ add: sum.add + f.add, del: sum.del + f.del }), { add: 0, del: 0 });

/** Porcelain v1 entries grouped the way a "changes" panel shows them. A file can be staged and unstaged. */
export function groupChanges(files) {
  const groups = { conflicts: [], staged: [], unstaged: [], untracked: [] };
  for (const file of files) {
    const xy = file.x + file.y;
    if (xy === "??") groups.untracked.push({ ...file, staged: false, status: "?" });
    else if (xy.includes("U") || xy === "AA" || xy === "DD") groups.conflicts.push({ ...file, staged: false, status: "U" });
    else {
      if (file.x !== " ") groups.staged.push({ ...file, staged: true, status: file.x });
      if (file.y !== " ") groups.unstaged.push({ ...file, staged: false, status: file.y });
    }
  }
  return groups;
}

export const changeKey = file => `${file.staged ? "s" : "w"}:${file.path}`;
