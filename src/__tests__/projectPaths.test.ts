import { describe, expect, it } from 'vitest';
import {
  projectDir,
  relativizeProjectPaths,
  resolveProjectPath,
  resolveProjectPaths,
} from '../utils/projectPaths';

const VN = '/home/demo/Orpaillage/orpaillage.vn';
const node = (params: Record<string, unknown>) => ({ id: 'n', data: { label: 'X', params } });

describe('projectPaths', () => {
  it('takes the folder of the .vn file', () => {
    expect(projectDir(VN)).toBe('/home/demo/Orpaillage');
    expect(projectDir('C:\\demo\\a.vn')).toBe('C:\\demo');
  });

  it('resolves ./ and ../ against the .vn folder', () => {
    expect(resolveProjectPath('/home/demo/Orpaillage', './donnees/s2.tif'))
      .toBe('/home/demo/Orpaillage/donnees/s2.tif');
    expect(resolveProjectPath('/home/demo/Orpaillage', '../images/wall.jpg'))
      .toBe('/home/demo/images/wall.jpg');
    expect(resolveProjectPath('C:\\demo', '.\\donnees\\s2.tif')).toBe('C:\\demo\\donnees\\s2.tif');
  });

  it('makes ./ path params absolute on open and leaves the rest alone', () => {
    const [out] = resolveProjectPaths([node({
      file_path: './donnees/s2.tif', path: 'output.csv', save_path: '/abs/model.pt',
      code: './not/a/path/param', r_band: 1,
    })], VN);
    expect(out.data.params).toEqual({
      file_path: '/home/demo/Orpaillage/donnees/s2.tif', path: 'output.csv',
      save_path: '/abs/model.pt', code: './not/a/path/param', r_band: 1,
    });
  });

  it('writes paths inside the .vn folder back as ./ on save', () => {
    const nodes = [node({ file_path: '/home/demo/Orpaillage/donnees/s2.tif' }),
                   node({ file_path: '/elsewhere/s1.tif' })];
    const out = relativizeProjectPaths(nodes, VN);
    expect(out[0].data.params.file_path).toBe('./donnees/s2.tif');
    expect(out[1]).toBe(nodes[1]);                       // untouched node kept as is
    expect(resolveProjectPaths(out, VN)[0].data.params.file_path)
      .toBe('/home/demo/Orpaillage/donnees/s2.tif');     // round trip
  });

  it('does not mutate the input nodes', () => {
    const nodes = [node({ file_path: './donnees/s2.tif' })];
    resolveProjectPaths(nodes, VN);
    expect(nodes[0].data.params.file_path).toBe('./donnees/s2.tif');
  });
});
