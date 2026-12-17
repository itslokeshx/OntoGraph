package cmd

import (
	"bytes"
	"os"
)

type Wrapper struct {
	cmd *Command
}

func InvokeParam(cmd *Command, name string) string {
	return cmd.Flag(name)
}

func InvokeLocal(name string) string {
	var cmd *Command
	return cmd.Flag(name)
}

func InvokeNew(name string) string {
	cmd := &Command{}
	return cmd.Flag(name)
}

func (w *Wrapper) ExecField(name string) string {
	return w.cmd.Flag(name)
}

func UseSamePkg(s string) string {
	return samePkgHelper(s)
}

func UseStdlib(f *os.File) string {
	var buf bytes.Buffer
	_ = buf.String()
	return f.Name()
}

func UseUntyped(x any) string {
	_ = x.AmbigMethod()
	return x.OnlyUniqueMethod()
}
