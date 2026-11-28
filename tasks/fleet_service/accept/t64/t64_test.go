package t64

import (
	"testing"

	"bench/fleetsvc/service"
	"bench/fleetsvc/store"
)

func TestLabeledOrders(t *testing.T) {
	orders := &service.Orders{S: store.NewMem()}
	created, err := orders.CreateLabeled("u1", 1250, "renewal")
	if err != nil {
		t.Fatal(err)
	}
	if created.Label != "renewal" {
		t.Fatalf("created label = %q", created.Label)
	}
	stored, err := orders.Get(created.ID)
	if err != nil || stored.Label != "renewal" {
		t.Fatalf("stored order = %+v, err = %v", stored, err)
	}
	legacy, err := orders.Create("u1", 100)
	if err != nil || legacy.Label != "" {
		t.Fatalf("legacy Create = %+v, err = %v", legacy, err)
	}
}
