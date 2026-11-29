package t106

import (
	"net/http"
	"net/http/httptest"
	"testing"
	"bench/fleetsvc/api"
	"bench/fleetsvc/service"
	"bench/fleetsvc/store"
)

func TestUserProfileRoute(t *testing.T) {
	m := store.NewMem(); u := &service.Users{S: m}; created, _ := u.CreateNamed("a@b", "Ada")
	a := &api.App{Users: u, Orders: &service.Orders{S: m}}
	w := httptest.NewRecorder(); a.Router().ServeHTTP(w, httptest.NewRequest(http.MethodGet, "/users/profile?id="+created.ID, nil))
	if w.Code != http.StatusOK { t.Fatalf("status = %d, body = %s", w.Code, w.Body) }
}
