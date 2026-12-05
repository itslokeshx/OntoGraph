package cmd

func samePkgHelper(s string) string {
	return s
}

func (c *Command) Sibling(name string) string {
	return name
}
