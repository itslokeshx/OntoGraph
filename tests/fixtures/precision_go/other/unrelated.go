package other

type Unrelated struct{}

func (u *Unrelated) String() string {
	return "unrelated"
}

func (u *Unrelated) Name() string {
	return "unrelated"
}

func (u *Unrelated) OnlyUniqueMethod() string {
	return "only"
}

func (u *Unrelated) AmbigMethod() string {
	return "one"
}
