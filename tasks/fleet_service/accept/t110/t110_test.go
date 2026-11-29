package t110

import (
	"testing"
	"bench/fleetsvc/service"
	"bench/fleetsvc/store"
)

func TestOrderReceiptService(t *testing.T) {
	o := &service.Orders{S: store.NewMem()}
	created, err := o.CreateLabeled("u1", 500, "priority")
	if err != nil { t.Fatal(err) }
	r, err := o.Receipt(created.ID)
	if err != nil || r.Label != "priority" || r.Amount != 500 { t.Fatalf("receipt = %+v, err = %v", r, err) }
	if _, err := o.Receipt("missing"); err != service.ErrNotFound { t.Fatalf("missing err = %v", err) }
}
