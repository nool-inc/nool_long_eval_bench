package t102

import (
	"testing"
	"bench/fleetsvc/service"
	"bench/fleetsvc/store"
)

func TestCreateNamed(t *testing.T) {
	u := &service.Users{S: store.NewMem()}
	named, err := u.CreateNamed("ada@example.com", "Ada")
	if err != nil || named.Name != "Ada" { t.Fatalf("named = %+v, err = %v", named, err) }
	legacy, err := u.Create("legacy@example.com")
	if err != nil || legacy.Name != "" { t.Fatalf("legacy = %+v, err = %v", legacy, err) }
}
