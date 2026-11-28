package t62

import (
	"testing"

	"bench/fleetsvc/service"
	"bench/fleetsvc/store"
)

func TestUserProfileUsesNamedUser(t *testing.T) {
	users := &service.Users{S: store.NewMem()}
	created, err := users.CreateNamed("grace@example.com", "Grace")
	if err != nil {
		t.Fatal(err)
	}
	profile, err := users.Profile(created.ID)
	if err != nil {
		t.Fatal(err)
	}
	if profile.ID != created.ID || profile.Email != created.Email || profile.Name != "Grace" {
		t.Fatalf("profile = %+v", profile)
	}
	if _, err := users.Profile("missing"); err == nil {
		t.Fatal("missing user must return an error")
	}
}
