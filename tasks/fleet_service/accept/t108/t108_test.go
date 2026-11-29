package t108

import (
	"testing"
	"bench/fleetsvc/service"
	"bench/fleetsvc/store"
)

func TestCreateLabeled(t *testing.T) {
	o := &service.Orders{S: store.NewMem()}
	labeled, err := o.CreateLabeled("u1", 500, "priority")
	if err != nil || labeled.Label != "priority" { t.Fatalf("labeled = %+v, err = %v", labeled, err) }
	legacy, err := o.Create("u1", 100)
	if err != nil || legacy.Label != "" { t.Fatalf("legacy = %+v, err = %v", legacy, err) }
}
