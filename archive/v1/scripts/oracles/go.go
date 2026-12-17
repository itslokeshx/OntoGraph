// The input is a JSON map of relative paths to source. No package code is built or run.
package main

import (
	"encoding/json"
	"go/ast"
	"go/parser"
	"go/token"
	"go/types"
	"os"
	"path"
	"sort"
)

func main() {
	sources := map[string]string{}
	if err := json.NewDecoder(os.Stdin).Decode(&sources); err != nil {
		panic(err)
	}
	fset := token.NewFileSet()
	packages := map[string][]*ast.File{}
	paths := make([]string, 0, len(sources))
	for p := range sources {
		paths = append(paths, p)
	}
	sort.Strings(paths)
	for _, p := range paths {
		f, err := parser.ParseFile(fset, p, sources[p], parser.SkipObjectResolution)
		if err == nil {
			key := path.Dir(p) + "/" + f.Name.Name
			packages[key] = append(packages[key], f)
		}
	}
	enc := json.NewEncoder(os.Stdout)
	for pkg, files := range packages {
		info := types.Info{Uses: map[*ast.Ident]types.Object{}, Selections: map[*ast.SelectorExpr]*types.Selection{}}
		// Deliberately no importer. Only local declarations with real source coordinates qualify.
		config := types.Config{Error: func(error) {}}
		_, _ = config.Check(pkg, fset, files, &info)
		for _, f := range files {
			ast.Inspect(f, func(n ast.Node) bool {
				c, ok := n.(*ast.CallExpr)
				if !ok {
					return true
				}
				var id *ast.Ident
				switch e := c.Fun.(type) {
				case *ast.Ident:
					id = e
				case *ast.SelectorExpr:
					id = e.Sel
				}
				target, ok := info.Uses[id].(*types.Func)
				if !ok || target.Pos() == token.NoPos {
					return true
				}
				a, b, t := fset.PositionFor(c.Pos(), false), fset.PositionFor(c.End(), false), fset.PositionFor(target.Pos(), false)
				_ = enc.Encode([]any{a.Filename, a.Offset, b.Offset, t.Filename, t.Line, target.Name()})
				return true
			})
		}
	}
}
