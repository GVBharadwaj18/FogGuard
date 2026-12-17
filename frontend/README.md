# FogGuard AI / Fog Mode Frontend Skeleton (Member 1)

React dashboard skeleton covering:
1. Journey entry (`POST /journeys` via SigV4 / API Gateway proxy)
2. Station Fog & Visibility monitor (16 North India fog-belt stations)
3. Live Connection Risk Gauge (`p_miss`, `tau_sec`, `alert_state`, `leg1_obs_age_sec`)
4. Plan B next-service recommendations & Bedrock explanation panel
5. Alert timeline (`AT_RISK`, `BACKUP_CHANGED`, `RECOVERED`, `MISSED`)
