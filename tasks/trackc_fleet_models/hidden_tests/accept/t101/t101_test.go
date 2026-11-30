package t101

import (
	"testing"
	"bench/fleetsvc/model"
)

func TestUserNameField(t *testing.T) {
	u := model.User{Name: "Ada"}
	if u.Name != "Ada" { t.Fatalf("Name = %q", u.Name) }
}
