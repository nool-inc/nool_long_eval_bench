package t112

import (
	"net/http"
	"net/http/httptest"
	"testing"
	"bench/fleetsvc/api"
	"bench/fleetsvc/service"
	"bench/fleetsvc/store"
)

func TestOrderReceiptRoute(t *testing.T) {
	m := store.NewMem(); o := &service.Orders{S: m}; created, _ := o.CreateLabeled("u1", 500, "priority")
	a := &api.App{Users: &service.Users{S: m}, Orders: o}
	w := httptest.NewRecorder(); a.Router().ServeHTTP(w, httptest.NewRequest(http.MethodGet, "/orders/receipt?id="+created.ID, nil))
	if w.Code != http.StatusOK { t.Fatalf("status = %d, body = %s", w.Code, w.Body) }
}
