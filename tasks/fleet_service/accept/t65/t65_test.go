package t65

import (
	"testing"

	"bench/fleetsvc/service"
	"bench/fleetsvc/store"
)

func TestOrderReceiptUsesLabeledOrder(t *testing.T) {
	orders := &service.Orders{S: store.NewMem()}
	created, err := orders.CreateLabeled("u1", 2500, "annual")
	if err != nil {
		t.Fatal(err)
	}
	receipt, err := orders.Receipt(created.ID)
	if err != nil {
		t.Fatal(err)
	}
	if receipt.ID != created.ID || receipt.Label != "annual" || receipt.Amount != 2500 {
		t.Fatalf("receipt = %+v", receipt)
	}
	if _, err := orders.Receipt("missing"); err == nil {
		t.Fatal("missing order must return an error")
	}
}
