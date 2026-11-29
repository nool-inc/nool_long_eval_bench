package t109

import (
	"testing"
	"bench/fleetsvc/model"
)

func TestReceiptProjection(t *testing.T) {
	r := model.ReceiptFromOrder(model.Order{ID: "o1", Label: "priority", Cents: 500})
	if r.ID != "o1" || r.Label != "priority" || r.Amount != 500 { t.Fatalf("receipt = %+v", r) }
}
