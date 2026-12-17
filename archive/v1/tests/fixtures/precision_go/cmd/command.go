package cmd

type Command struct {
	label string
}

func (c *Command) Flag(name string) string {
	return c.label + ":" + name
}

func (c *Command) Run(name string) string {
	return c.Flag(name)
}
