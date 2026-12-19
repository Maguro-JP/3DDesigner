"""Winding regressions for the parametric torso/head/leg loft (not arms)."""
import json
import struct
import unittest
from collections import defaultdict

from figure_base import _signed_volume, base_body_parts, build_base_body


def check_components(test, vertices, faces):
    edges = defaultdict(list)
    neighbours = defaultdict(set)
    for a, b, c in faces:
        for p, q in ((a, b), (b, c), (c, a)):
            edges[min(p, q), max(p, q)].append(p < q)
            neighbours[p].add(q)
            neighbours[q].add(p)
    test.assertTrue(edges)
    test.assertEqual(sum(len(v) != 2 for v in edges.values()), 0)
    test.assertEqual(sum(v[0] == v[1] for v in edges.values()), 0)
    ids = {}
    for vertex in neighbours:
        if vertex in ids:
            continue
        stack = [vertex]
        while stack:
            i = stack.pop()
            if i not in ids:
                ids[i] = vertex
                stack.extend(neighbours[i])
    groups = defaultdict(list)
    for face in faces:
        groups[ids[face[0]]].append(face)
    for component in groups.values():
        test.assertGreater(_signed_volume(vertices, component), 0)


class TestFigureCapWinding(unittest.TestCase):
    def test_closed_outward_loft_components(self):
        for options in ({}, {"height": 1.7, "segments": 32}):
            with self.subTest(options=options):
                vertices, faces, _ = base_body_parts(options)
                check_components(self, vertices, faces)

    def test_exported_glb_loft_has_closed_outward_components(self):
        raw = build_base_body({})["glb"]
        self.assertEqual(struct.unpack_from("<III", raw), (0x46546C67, 2, len(raw)))
        n = struct.unpack_from("<I", raw, 12)[0]
        doc = json.loads(raw[20:20 + n])
        bin_at = 28 + n
        positions = []
        for i in range(doc["accessors"][0]["count"]):
            positions.append(struct.unpack_from("<3f", raw, bin_at + doc["bufferViews"][0]["byteOffset"] + i * 12))
        indices = []
        for i in range(doc["accessors"][1]["count"] // 3):
            indices.append(struct.unpack_from("<3I", raw, bin_at + doc["bufferViews"][1]["byteOffset"] + i * 12))
        loft_v, loft_f, _ = base_body_parts({})
        self.assertGreater(len(indices), len(loft_f))
        self.assertTrue(all(max(face) < len(loft_v) for face in indices[:len(loft_f)]))
        self.assertTrue(all(min(face) >= len(loft_v) for face in indices[len(loft_f):]))
        check_components(self, positions[:len(loft_v)], indices[:len(loft_f)])
