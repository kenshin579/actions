//go:build integration

package fixture

import "testing"

// PR 검사는 통합 테스트를 돌리지 않는다. 이 테스트가 돌면 실패한다.
func TestIntegrationIsExcluded(t *testing.T) {
	t.Fatal("integration 태그 테스트가 PR 검사에서 돌았다")
}
