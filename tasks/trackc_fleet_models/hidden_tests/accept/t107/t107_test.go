package t107

import (
	"testing"
	"bench/fleetsvc/model"
)

func TestOrderLabelField(t *testing.T) {
	o := model.Order{Label: "priority"}
	if o.Label != "priority" { t.Fatalf("Label = %q", o.Label) }
}
