package t104

import (
	"testing"
	"bench/fleetsvc/service"
	"bench/fleetsvc/store"
)

func TestUserProfileService(t *testing.T) {
	u := &service.Users{S: store.NewMem()}
	created, err := u.CreateNamed("ada@example.com", "Ada")
	if err != nil { t.Fatal(err) }
	p, err := u.Profile(created.ID)
	if err != nil || p.Name != "Ada" || p.Email != "ada@example.com" { t.Fatalf("profile = %+v, err = %v", p, err) }
	if _, err := u.Profile("missing"); err != service.ErrNotFound { t.Fatalf("missing err = %v", err) }
}
