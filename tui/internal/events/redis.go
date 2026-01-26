package events

import (
	"context"
	"encoding/json"

	"github.com/redis/go-redis/v9"
)

type MediaEvent struct {
	Event   string         `json:"event"`
	MediaID string         `json:"media_id"`
	Data    map[string]any `json:"data"`
}

func Listen(ctx context.Context, addr string, onStatus func(bool), onEvent func(MediaEvent)) {
	rdb := redis.NewClient(&redis.Options{Addr: addr})
	defer rdb.Close()

	if err := rdb.Ping(ctx).Err(); err != nil {
		onStatus(false)
		return
	}
	onStatus(true)

	sub := rdb.Subscribe(ctx, "media:events")
	defer sub.Close()

	ch := sub.Channel()
	for {
		select {
		case <-ctx.Done():
			return
		case msg, ok := <-ch:
			if !ok {
				return
			}
			var ev MediaEvent
			if json.Unmarshal([]byte(msg.Payload), &ev) == nil {
				onEvent(ev)
			}
		}
	}
}
