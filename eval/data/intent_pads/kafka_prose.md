Every governance event is published to an external Kafka analytics pipeline.
The producer serialises the drift score, the warden decision and the reasoning
trace as JSON and streams them to an analytics topic, where downstream
dashboards and long-term retention live outside the service.
