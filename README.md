# PYGRAMMARR

Telegram Bot for adding series to [Sonarr](https://github.com/Sonarr/Sonarr) or movies to [Radarr](https://github.com/Radarr/Radarr) written in Python.

> [!IMPORTANT]  
> PyGrammArr only works with Sonarr V4, because of some breaking API changes between V3 and V4.

## COMMANDS

These are the default commands:

- `/help`: gives an overview of all the commands with their action
- `/radarr` : start adding a movie to Radarr
- `/sonarr` : start adding a series to Sonarr
- `/cancel` : abort current operation


## Compose File example

```yaml
services:
  pygrammarr:
    image: ghcr.io/mlniang/pygrammarr:latest
    restart: unless-stopped
    network_mode: host
    env_file:
      - .env # .env.example pre§filled
```