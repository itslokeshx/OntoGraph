package main

import (
	"fmt"
	"example.com/demo/util"
)

type Service struct{}

func (s *Service) Handle(req string) string {
	cleaned := util.Clean(req)
	SharedOp(cleaned)
	fmt.Println(cleaned)
	return s.finish(cleaned)
}

func (s *Service) finish(val string) string {
	return val
}

func main() {
	svc := &Service{}
	svc.Handle("hi")
}
