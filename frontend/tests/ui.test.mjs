import assert from "node:assert/strict";
import { test } from "node:test";
import { layout } from "../js/graph3d.js";
import { html, masked, spark } from "../js/ui.js";

test("evidence text cannot inject markup", () => {
  const evil = '<img src=x onerror=alert(1)>"\'';
  assert.ok(!String(html`<p title="${evil}">${evil}</p>`).includes("<img"));
  assert.ok(!String(masked(evil)).includes("<img"));
});
test("masked spans are shown as marks", () => assert.equal(String(masked("a [MASKED:JWT] b")), "a <mark>JWT</mark> b"));
test("blocked instructions are shown", () => assert.match(String(masked("[BLOCKED:INSTRUCTION]")), /class="block"/));
test("graph layout runs left to right along dependencies", () => {
  const p = layout([["a", "b"], ["b", "c"], ["x", "c"]]);
  assert.ok(p.a[0] < p.b[0] && p.b[0] < p.c[0] && p.x[0] < p.c[0]);
});
test("a graph with a cycle still lays out", () => assert.equal(Object.keys(layout([["a", "b"], ["b", "a"]])).length, 2));
test("sparkline survives a flat series", () => assert.ok(!String(spark([[0, 1], [1, 1]])).includes("NaN")));
