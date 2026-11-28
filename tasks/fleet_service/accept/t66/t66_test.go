package t66

import (
	"encoding/json"
	"net/http/httptest"
	"testing"

	"bench/fleetsvc/api"
	"bench/fleetsvc/model"
	"bench/fleetsvc/service"
	"bench/fleetsvc/store"
)

func TestOrderReceiptEndpoint(t *testing.T) {
	s := store.NewMem()
	app := &api.App{Users: &service.Users{S: s}, Orders: &service.Orders{S: s}}
	created, err := app.Orders.CreateLabeled("u1", 3300, "upgrade")
	if err != nil {
		t.Fatal(err)
	}
	rec := httptest.NewRecorder()
	app.Router().ServeHTTP(rec, httptest.NewRequest("GET", "/orders/receipt?id="+created.ID, nil))
	if rec.Code != 200 {
		t.Fatalf("status = %d, body = %s", rec.Code, rec.Body.String())
	}
	var got model.OrderReceipt
	if err := json.Unmarshal(rec.Body.Bytes(), &got); err != nil || got.Label != "upgrade" || got.Amount != 3300 {
		t.Fatalf("receipt = %+v, err = %v", got, err)
	}
	missing := httptest.NewRecorder()
	app.Router().ServeHTTP(missing, httptest.NewRequest("GET", "/orders/receipt?id=missing", nil))
	if missing.Code != 404 {
		t.Fatalf("missing status = %d", missing.Code)
	}
}
