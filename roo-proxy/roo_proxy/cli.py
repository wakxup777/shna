"""CLI interface for Roo Proxy."""

from __future__ import annotations

import logging
import sys
from pathlib import Path

import click
from rich.console import Console
from rich.table import Table

from .config import (
    DEFAULT_CONFIG_FILE,
    ProviderConfig,
    generate_default_config,
    load_config,
    save_config,
)
from .proxy import ProxyServer

console = Console()


def setup_logging(verbose: bool = False, log_file: str = "") -> None:
    """Configure logging for the proxy."""
    level = logging.DEBUG if verbose else logging.INFO
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stderr)]
    if log_file:
        handlers.append(logging.FileHandler(log_file))
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=handlers,
    )


@click.group()
@click.version_option(version="0.2.0", prog_name="roo-proxy")
def main() -> None:
    """Roo Proxy - Multi-format AI proxy with format translation.

    Routes requests between OpenAI and Anthropic API formats,
    with full CORS support for browser-based tools like app.roocode.com.
    """


@main.command()
@click.option("--host", default=None, help="Bind address (default: 0.0.0.0)")
@click.option("--port", "-p", default=None, type=int, help="Bind port (default: 8080)")
@click.option("--config", "-c", default=None, type=click.Path(), help="Config file path")
@click.option("--verbose", "-v", is_flag=True, help="Enable debug logging")
def start(host: str | None, port: int | None, config: str | None, verbose: bool) -> None:
    """Start the proxy server."""
    config_path = Path(config) if config else None
    cfg = load_config(config_path)

    if host:
        cfg.host = host
    if port:
        cfg.port = port

    setup_logging(verbose=verbose, log_file=cfg.log_file)

    active = cfg.get_active_provider()
    console.print(f"[bold green]Roo Proxy v0.2.0[/bold green]")
    console.print(f"  Listening on: [cyan]http://{cfg.host}:{cfg.port}[/cyan]")
    console.print(f"  Active provider: [yellow]{active.name if active else 'none'}[/yellow]")
    console.print(f"  Format: [yellow]{active.get_format() if active else 'n/a'}[/yellow]")
    console.print(f"  Format translation: [yellow]{'enabled' if cfg.translate_formats else 'disabled'}[/yellow]")
    console.print(f"  CORS: [yellow]{'enabled' if cfg.cors.enabled else 'disabled'}[/yellow]")
    console.print(f"  Providers: {len(cfg.providers)}")
    console.print()
    console.print("[dim]Endpoints:[/dim]")
    console.print(f"  OpenAI:    [bold]http://{cfg.host}:{cfg.port}/v1/chat/completions[/bold]")
    console.print(f"  Anthropic: [bold]http://{cfg.host}:{cfg.port}/v1/messages[/bold]")
    console.print(f"  Models:    [bold]http://{cfg.host}:{cfg.port}/v1/models[/bold]")
    console.print(f"  Health:    [bold]http://{cfg.host}:{cfg.port}/health[/bold]")
    console.print()
    console.print("[dim]Configure Roo Code / app.roocode.com to use:[/dim]")
    console.print(f"  [bold]http://{cfg.host}:{cfg.port}/v1[/bold]")
    console.print()

    server = ProxyServer(cfg)
    server.run()


@main.command()
@click.option("--config", "-c", default=None, type=click.Path(), help="Config file path")
def init(config: str | None) -> None:
    """Generate a default configuration file."""
    config_path = Path(config) if config else DEFAULT_CONFIG_FILE
    if config_path.exists():
        if not click.confirm(f"{config_path} already exists. Overwrite?"):
            return
    cfg = generate_default_config()
    save_config(cfg, config_path)
    console.print(f"[green]Config written to {config_path}[/green]")
    console.print("[dim]Edit the file to add your API keys or set environment variables.[/dim]")


@main.command()
@click.option("--config", "-c", default=None, type=click.Path(), help="Config file path")
def status(config: str | None) -> None:
    """Show current configuration and provider status."""
    config_path = Path(config) if config else None
    cfg = load_config(config_path)

    table = Table(title="Roo Proxy Configuration")
    table.add_column("Setting", style="cyan")
    table.add_column("Value")

    table.add_row("Host", cfg.host)
    table.add_row("Port", str(cfg.port))
    table.add_row("Log Requests", str(cfg.log_requests))
    table.add_row("Auth Token", "set" if cfg.auth_token else "not set")
    table.add_row("Default Provider", cfg.default_provider or "auto")
    table.add_row("Format Translation", "enabled" if cfg.translate_formats else "disabled")
    table.add_row("CORS", "enabled" if cfg.cors.enabled else "disabled")

    console.print(table)
    console.print()

    ptable = Table(title="Providers")
    ptable.add_column("Name", style="cyan")
    ptable.add_column("Base URL")
    ptable.add_column("Format")
    ptable.add_column("Enabled")
    ptable.add_column("Priority")
    ptable.add_column("API Key")
    ptable.add_column("Rate Limit")
    ptable.add_column("Models")

    for p in cfg.providers:
        key_status = "[green]set[/green]" if p.resolve_api_key() else "[red]missing[/red]"
        ptable.add_row(
            p.name,
            p.base_url,
            p.get_format(),
            "[green]yes[/green]" if p.enabled else "[red]no[/red]",
            str(p.priority),
            key_status,
            str(p.rate_limit) if p.rate_limit else "unlimited",
            str(len(p.models)),
        )

    console.print(ptable)


@main.command()
@click.argument("name")
@click.argument("base_url")
@click.option("--api-key", default="", help="API key or $ENV_VAR reference")
@click.option("--api-format", default="", help="API format: openai, anthropic (auto-detected if empty)")
@click.option("--priority", default=0, type=int, help="Provider priority")
@click.option("--config", "-c", default=None, type=click.Path(), help="Config file path")
def add_provider(
    name: str, base_url: str, api_key: str, api_format: str, priority: int, config: str | None
) -> None:
    """Add a new provider to the configuration."""
    config_path = Path(config) if config else None
    cfg = load_config(config_path)

    existing = cfg.get_provider(name)
    if existing:
        console.print(f"[yellow]Provider '{name}' already exists. Updating.[/yellow]")
        existing.base_url = base_url
        if api_key:
            existing.api_key = api_key
        if api_format:
            existing.api_format = api_format
        existing.priority = priority
    else:
        cfg.providers.append(
            ProviderConfig(
                name=name,
                base_url=base_url,
                api_key=api_key,
                api_format=api_format,
                priority=priority,
            )
        )

    save_config(cfg, config_path)
    console.print(f"[green]Provider '{name}' saved.[/green]")


@main.command()
@click.argument("name")
@click.option("--config", "-c", default=None, type=click.Path(), help="Config file path")
def remove_provider(name: str, config: str | None) -> None:
    """Remove a provider from the configuration."""
    config_path = Path(config) if config else None
    cfg = load_config(config_path)

    cfg.providers = [p for p in cfg.providers if p.name != name]
    save_config(cfg, config_path)
    console.print(f"[green]Provider '{name}' removed.[/green]")


@main.command()
@click.argument("name")
@click.option("--config", "-c", default=None, type=click.Path(), help="Config file path")
def set_default(name: str, config: str | None) -> None:
    """Set the default provider."""
    config_path = Path(config) if config else None
    cfg = load_config(config_path)

    provider = cfg.get_provider(name)
    if not provider:
        console.print(f"[red]Provider '{name}' not found.[/red]")
        raise SystemExit(1)

    cfg.default_provider = name
    save_config(cfg, config_path)
    console.print(f"[green]Default provider set to '{name}'.[/green]")


if __name__ == "__main__":
    main()
