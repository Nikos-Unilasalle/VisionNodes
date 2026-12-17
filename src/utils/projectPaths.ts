/**
 * Project-relative file paths in .vn files.
 *
 * A path param written "./data/scene.tif" or "../images/wall.jpg" is relative to
 * the folder of the .vn file: it is made absolute when the project is opened
 * (the engine only sees absolute paths) and written back relative when the
 * project is saved, so a project folder can move between machines.
 *
 * Only "./" and "../" values are resolved: bare relative names such as an
 * export's default "output.csv" keep their current meaning.
 */

type Params = Record<string, unknown>;
interface GraphNode { data?: { params?: Params } & Record<string, unknown> }

const PATH_KEY = /path$/i;
const RELATIVE = /^\.\.?[\\/]/;

export function projectDir(vnPath: string): string {
  const cut = Math.max(vnPath.lastIndexOf('/'), vnPath.lastIndexOf('\\'));
  return cut >= 0 ? vnPath.slice(0, cut) : '';
}

function sepOf(dir: string): string {
  return dir.includes('\\') && !dir.includes('/') ? '\\' : '/';
}

/** Join dir + relative path, collapsing "." and ".." segments. */
export function resolveProjectPath(dir: string, rel: string): string {
  const sep = sepOf(dir);
  const parts = dir.split(/[\\/]/);
  for (const seg of rel.split(/[\\/]/)) {
    if (seg === '' || seg === '.') continue;
    if (seg === '..') { if (parts.length > 1) parts.pop(); continue; }
    parts.push(seg);
  }
  return parts.join(sep);
}

/** "./sub/file" when abs lies inside dir, else abs unchanged. */
export function relativizeProjectPath(dir: string, abs: string): string {
  if (!dir) return abs;
  const norm = (s: string) => s.replace(/\\/g, '/');
  const root = norm(dir).replace(/\/+$/, '') + '/';
  const target = norm(abs);
  return target.startsWith(root) ? `./${target.slice(root.length)}` : abs;
}

function mapPathParams<T extends GraphNode>(nodes: T[], fn: (value: string) => string): T[] {
  return nodes.map(node => {
    const params = node.data?.params;
    if (!params) return node;
    let changed = false;
    const next: Params = {};
    for (const [key, value] of Object.entries(params)) {
      const mapped = PATH_KEY.test(key) && typeof value === 'string' && value ? fn(value) : value;
      if (mapped !== value) changed = true;
      next[key] = mapped;
    }
    return changed ? { ...node, data: { ...node.data, params: next } } : node;
  });
}

/** On open: "./x" and "../x" path params become absolute, relative to the .vn folder. */
export function resolveProjectPaths<T extends GraphNode>(nodes: T[], vnPath: string): T[] {
  const dir = projectDir(vnPath);
  if (!dir) return nodes;
  return mapPathParams(nodes, v => (RELATIVE.test(v) ? resolveProjectPath(dir, v) : v));
}

/** On save: absolute path params inside the .vn folder are written back as "./x". */
export function relativizeProjectPaths<T extends GraphNode>(nodes: T[], vnPath: string): T[] {
  const dir = projectDir(vnPath);
  if (!dir) return nodes;
  return mapPathParams(nodes, v => relativizeProjectPath(dir, v));
}
