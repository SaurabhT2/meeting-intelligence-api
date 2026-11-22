import argparse
import asyncio
import contextlib
from datetime import datetime, timezone
from pathlib import Path


async def copy_stream(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while chunk := await reader.read(64 * 1024):
            writer.write(chunk)
            await writer.drain()
    except (ConnectionError, asyncio.CancelledError):
        pass
    finally:
        with contextlib.suppress(Exception):
            writer.write_eof()
        with contextlib.suppress(Exception):
            await writer.drain()


async def main() -> None:
    parser = argparse.ArgumentParser(description="Private WSL-to-Windows Ollama TCP relay")
    parser.add_argument("--listen-host", required=True)
    parser.add_argument("--listen-port", type=int, default=11436)
    parser.add_argument("--upstream-host", default="127.0.0.1")
    parser.add_argument("--upstream-port", type=int, default=11434)
    parser.add_argument("--log-file", required=True)
    args = parser.parse_args()
    log_path = Path(args.log_file)
    log_path.parent.mkdir(parents=True, exist_ok=True)

    def log(message: str) -> None:
        stamp = datetime.now(timezone.utc).isoformat()
        with log_path.open("a", encoding="utf-8") as stream:
            stream.write(f"{stamp} {message}\n")

    async def handle(
        client_reader: asyncio.StreamReader,
        client_writer: asyncio.StreamWriter,
    ) -> None:
        upstream_writer = None
        try:
            upstream_reader, upstream_writer = await asyncio.open_connection(
                args.upstream_host, args.upstream_port
            )
            await asyncio.gather(
                copy_stream(client_reader, upstream_writer),
                copy_stream(upstream_reader, client_writer),
            )
        except (ConnectionError, OSError) as exc:
            log(f"connection error: {type(exc).__name__}")
        finally:
            for writer in (client_writer, upstream_writer):
                if writer is not None:
                    writer.close()
                    with contextlib.suppress(Exception):
                        await writer.wait_closed()

    server = await asyncio.start_server(handle, args.listen_host, args.listen_port)
    log(f"listening on {args.listen_host}:{args.listen_port}; upstream 127.0.0.1:11434")
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
