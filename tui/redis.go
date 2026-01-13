package main

import (
	"context"
	"encoding/json"

	tea "github.com/charmbracelet/bubbletea"
	"github.com/redis/go-redis/v9"
)

type MediaEvent struct {
	Event   string         `json:"event"`
	MediaID string         `json:"media_id"`
	Data    map[string]any `json:"data"`
}

func ListenRedisEvents(ctx context.Context, addr string, p *tea.Program) {
	rdb := redis.NewClient(&redis.Options{Addr: addr})
	defer rdb.Close()

	if err := rdb.Ping(ctx).Err(); err != nil {
		p.Send(redisStatusMsg(false))
		return
	}
	p.Send(redisStatusMsg(true))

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
				p.Send(redisEventMsg(ev))
			}
		}
	}
}
