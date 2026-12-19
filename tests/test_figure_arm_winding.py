import json
import struct
import unittest
from collections import defaultdict

from figure_base import base_body_parts, build_base_body, PARAM_RANGES, DEFAULTS


def sub(a, b):
    return tuple(x-y for x, y in zip(a, b))


def dot(a, b):
    return sum(x*y for x, y in zip(a, b))


def decode(glb):
    size, = struct.unpack_from("<I", glb, 12)
    doc = json.loads(glb[20:20+size])
    payload = 28+size

    def read(index, fmt):
        acc = doc["accessors"][index]
        view = doc["bufferViews"][acc["bufferView"]]
        start = payload + view.get("byteOffset", 0) + acc.get("byteOffset", 0)
        stride = struct.calcsize(fmt)
        return list(struct.iter_unpack(fmt, glb[start:start+stride*acc["count"]]))

    flat = [i for (i,) in read(1, "<I")]
    return read(0, "<3f"), list(zip(flat[::3], flat[1::3], flat[2::3]))


class ArmWindingTest(unittest.TestCase):
    def test_both_arms_outward_and_manifold_in_exported_glb(self):
        for segments in (*PARAM_RANGES["segments"], DEFAULTS["segments"]):
            opts = {"segments": segments}
            loft_v, loft_f, arms = base_body_parts(opts)
            vertices, faces = decode(build_base_body(opts)["glb"])
            v0, f0 = len(loft_v), len(loft_f)
            for side, (arm_v, arm_f) in enumerate(arms):
                with self.subTest(segments=segments, side=side):
                    v1, f1 = v0 + len(arm_v), f0 + len(arm_f)
                    shoulder, tip = vertices[v1-2:v1]
                    axis = sub(tip, shoulder)
                    edges = defaultdict(list)
                    side_count, caps = 0, set()
                    for tri in faces[f0:f1]:
                        self.assertTrue(all(v0 <= i < v1 for i in tri))
                        a,b,c = [vertices[i] for i in tri]
                        u,v = sub(b,a),sub(c,a)
                        normal = tuple(u[(j+1)%3]*v[(j+2)%3]-u[(j+2)%3]*v[(j+1)%3] for j in range(3))
                        if v1-2 in tri:
                            caps.add("shoulder")
                            self.assertLess(dot(normal, axis), 0)
                        elif v1-1 in tri:
                            caps.add("tip")
                            self.assertGreater(dot(normal, axis), 0)
                        else:
                            side_count += 1
                            offset = sub(tuple(sum(p[j] for p in (a,b,c))/3 for j in range(3)), shoulder)
                            radial = sub(offset, tuple(x*dot(offset,axis)/dot(axis,axis) for x in axis))
                            self.assertGreater(dot(normal, radial), 0)
                        for e in zip(tri, tri[1:]+tri[:1]):
                            edges[tuple(sorted(e))].append(e)
                    self.assertEqual(caps, {"shoulder", "tip"})
                    self.assertGreater(side_count, 0)
                    self.assertTrue(all(len(es)==2 and es[0]==es[1][::-1] for es in edges.values()))
                v0, f0 = v1, f1


if __name__ == "__main__":
    unittest.main()
