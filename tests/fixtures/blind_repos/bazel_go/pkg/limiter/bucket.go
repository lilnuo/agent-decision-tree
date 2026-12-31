package limiter
type Bucket struct { Cap int }
func (b *Bucket) Allow() bool { return b.Cap > 0 }
