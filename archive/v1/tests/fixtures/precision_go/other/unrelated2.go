package other

type UnrelatedTwo struct{}

func (u *UnrelatedTwo) AmbigMethod() string {
	return "two"
}
