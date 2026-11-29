package t103

import (
	"testing"
	"bench/fleetsvc/model"
)

func TestProfileProjection(t *testing.T) {
	p := model.ProfileFromUser(model.User{ID: "u1", Email: "a@b", Name: "Ada"})
	if p.ID != "u1" || p.Email != "a@b" || p.Name != "Ada" { t.Fatalf("profile = %+v", p) }
}
