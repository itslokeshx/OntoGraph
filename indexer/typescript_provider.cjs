// CompilerHost reads only source supplied by the archive. No project modules or plugins are loaded.
"use strict";
const fs = require("node:fs");
const ts = require(process.argv[2]);
const files = JSON.parse(fs.readFileSync(0, "utf8"));
const docs = new Map(Object.entries(files).map(([path, text]) => ["/" + path, text]));
const dirs = new Set(["/"]);
for (const path of docs.keys()) {
  for (let i = path.indexOf("/", 1); i >= 0; i = path.indexOf("/", i + 1)) dirs.add(path.slice(0, i));
}
const options = {
  allowJs: true, checkJs: true, noLib: true, noEmit: true, types: [],
  jsx: ts.JsxEmit.Preserve, moduleResolution: ts.ModuleResolutionKind.NodeJs,
  target: ts.ScriptTarget.Latest, module: ts.ModuleKind.ESNext
};
const host = {
  getDefaultLibFileName: () => "", getCurrentDirectory: () => "/",
  getCanonicalFileName: x => x, useCaseSensitiveFileNames: () => true,
  getNewLine: () => "\n", fileExists: x => docs.has(x), readFile: x => docs.get(x),
  directoryExists: x => dirs.has(x), getDirectories: () => [], writeFile: () => {},
  getSourceFile: (name, version) => docs.has(name) ? ts.createSourceFile(name, docs.get(name), version, true) : undefined
};
const program = ts.createProgram([...docs.keys()], options, host);
const checker = program.getTypeChecker();
const results = [];
const offsets = new Map();
function byteOffset(source, pos) {
  if (!offsets.has(source)) {
    const table = new Uint32Array(source.text.length + 1);
    let offset = 0, i = 0;
    for (const c of source.text) {
      table[i] = offset;
      i += c.length;
      offset += Buffer.byteLength(c);
    }
    table[i] = offset;
    offsets.set(source, table);
  }
  return offsets.get(source)[pos];
}
for (const source of program.getSourceFiles()) {
  const stack = [source];
  while (stack.length) {
    const n = stack.pop();
    if (ts.isCallExpression(n) || ts.isNewExpression(n)) {
      const signature = checker.getResolvedSignature(n);
      const d = signature && signature.declaration;
      let target = null;
      if (d && d.pos >= 0 && docs.has(d.getSourceFile().fileName)) {
        const file = d.getSourceFile();
        const symbol = d.name && checker.getSymbolAtLocation(d.name);
        const bodies = (symbol?.declarations || []).filter(item => item.body && ts.isFunctionLike(item));
        const implementation = d.body ? d : bodies.length === 1 ? bodies[0] : undefined;
        const implSource = implementation?.getSourceFile();
        const impl = implementation && docs.has(implSource.fileName) ? [
          implSource.fileName.slice(1), byteOffset(implSource, implementation.getStart(implSource)),
          byteOffset(implSource, implementation.end)
        ] : null;
        target = [file.fileName.slice(1), byteOffset(file, d.getStart(file)), byteOffset(file, d.end),
                  file.getLineAndCharacterOfPosition(d.getStart(file)).line + 1, ts.SyntaxKind[d.kind], impl];
      }
      results.push([source.fileName.slice(1), byteOffset(source, n.getStart(source)), byteOffset(source, n.end), target]);
    }
    if ((ts.isJsxOpeningElement(n) || ts.isJsxSelfClosingElement(n)) &&
        (ts.isPropertyAccessExpression(n.tagName) || /^\p{Lu}/u.test(n.tagName.getText(source)))) {
      const tag = n.tagName;
      let symbol = checker.getSymbolAtLocation(tag);
      if (symbol && (symbol.flags & ts.SymbolFlags.Alias)) symbol = checker.getAliasedSymbol(symbol);
      const decl = symbol?.valueDeclaration;
      if (decl && decl.pos >= 0 && docs.has(decl.getSourceFile().fileName)) {
        const target = decl.getSourceFile();
        const start = decl.getStart(target);
        const receipt = [target.fileName.slice(1), byteOffset(target, start), byteOffset(target, decl.end),
                         target.getLineAndCharacterOfPosition(start).line + 1, ts.SyntaxKind[decl.kind],
                         null, "component_site"];
        results.push([source.fileName.slice(1), byteOffset(source, n.getStart(source)), byteOffset(source, n.end), receipt]);
      }
    }
    ts.forEachChild(n, child => { stack.push(child); });
  }
}
process.stdout.write(JSON.stringify({version: ts.version, sites: results}));
