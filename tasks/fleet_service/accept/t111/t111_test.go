package t111

import (
	"net/http"
	"net/http/httptest"
	"testing"
	"bench/fleetsvc/api"
	"bench/fleetsvc/service"
	"bench/fleetsvc/store"
)

func TestOrderReceiptHandler(t *testing.T) {
	o := &service.Orders{S: store.NewMem()}; created, _ := o.CreateLabeled("u1", 500, "priority")
	a := &api.App{Orders: o}; w := httptest.NewRecorder()
	a.OrderReceiptHandler(w, httptest.NewRequest(http.MethodGet, "/?id="+created.ID, nil))
	if w.Code != http.StatusOK { t.Fatalf("status = %d, body = %s", w.Code, w.Body) }
	w = httptest.NewRecorder(); a.OrderReceiptHandler(w, httptest.NewRequest(http.MethodGet, "/?id=missing", nil))
	if w.Code != http.StatusNotFound { t.Fatalf("missing status = %d", w.Code) }
}
