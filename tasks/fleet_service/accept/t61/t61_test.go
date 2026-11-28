package t61

import (
	"testing"

	"bench/fleetsvc/service"
	"bench/fleetsvc/store"
)

func TestNamedUsers(t *testing.T) {
	users := &service.Users{S: store.NewMem()}
	created, err := users.CreateNamed("ada@example.com", "Ada")
	if err != nil {
		t.Fatal(err)
	}
	if created.Name != "Ada" {
		t.Fatalf("created name = %q, want Ada", created.Name)
	}
	stored, err := users.Get(created.ID)
	if err != nil || stored.Name != "Ada" {
		t.Fatalf("stored user = %+v, err = %v", stored, err)
	}
	legacy, err := users.Create("legacy@example.com")
	if err != nil || legacy.Name != "" {
		t.Fatalf("legacy Create = %+v, err = %v", legacy, err)
	}
}
