package t105

import (
	"net/http"
	"net/http/httptest"
	"testing"
	"bench/fleetsvc/api"
	"bench/fleetsvc/service"
	"bench/fleetsvc/store"
)

func TestUserProfileHandler(t *testing.T) {
	u := &service.Users{S: store.NewMem()}
	created, _ := u.CreateNamed("ada@example.com", "Ada")
	a := &api.App{Users: u}
	w := httptest.NewRecorder()
	a.UserProfileHandler(w, httptest.NewRequest(http.MethodGet, "/?id="+created.ID, nil))
	if w.Code != http.StatusOK { t.Fatalf("status = %d, body = %s", w.Code, w.Body) }
	w = httptest.NewRecorder()
	a.UserProfileHandler(w, httptest.NewRequest(http.MethodGet, "/?id=missing", nil))
	if w.Code != http.StatusNotFound { t.Fatalf("missing status = %d", w.Code) }
}
