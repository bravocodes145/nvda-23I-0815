"""Connect or verify the hosted replay from an instructor's terminal."""
import argparse
import getpass
import http.client
import json
import os
import sys
import warnings

HOST = "13-239-232-157.sslip.io"
ORIGIN = "https://" + HOST


def hidden_input(variable, prompt):
    if variable in os.environ:
        return os.environ[variable].strip()
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        return getpass.getpass(prompt).strip()


def submit(practice, verify, url, session, key, token):
    connection = http.client.HTTPSConnection(HOST, timeout=130)
    headers = {"Content-Type": "application/json", "Origin": ORIGIN, "Authorization": "Bearer " + key}
    data = json.dumps({"MARKET_API_URL": url, "MARKET_API_TOKEN": token,
                       "SESSION_ID": session, "check_only": verify})
    try:
        connection.request("POST", "/demo/connect" if practice else "/connect", data, headers=headers)
        result = connection.getresponse()
        try:
            message = json.loads(result.read(16384))["message"]
        except (ValueError, TypeError, KeyError):
            message = "The setup service did not return a response message."
        return result.status, message
    finally:
        connection.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--practice", action="store_true", help="Use the separate demo deployment.")
    parser.add_argument("--check", action="store_true", help="Verify configuration without starting replay.")
    parser.add_argument("--market-api-url", help="Public HTTPS Market API base URL.")
    parser.add_argument("--session-id", help="Exact replay session ID.")
    args = parser.parse_args()
    try:
        market = args.market_api_url or (ORIGIN + "/demo-market" if args.practice else input("Market API URL: ").strip())
        key = hidden_input("DEMO_SETUP_KEY" if args.practice else "REPLAY_SETUP_KEY", "Setup key: ")
        if not key:
            parser.error("A setup key is required.")
        token = hidden_input("DEMO_MARKET_TOKEN" if args.practice else "MARKET_API_TOKEN",
                             "Market API token (Enter to use the existing token): ")
        session = args.session_id or os.getenv("SESSION_ID") or ("nvda-demo" if args.practice else
                   input("Session ID (Enter to use the existing session): ").strip())
        code, message = submit(args.practice, args.check, market.strip(), session, key, token)
    except (EOFError, getpass.GetPassWarning):
        print("Use an interactive terminal or set the private credential environment variables.", file=sys.stderr)
        return 1
    except (OSError, ValueError, http.client.HTTPException):
        print("Unable to reach the HTTPS setup service. Check Agent status before retrying.", file=sys.stderr)
        return 1
    print(message if code == 200 else f"HTTP {code}: {message}")
    return 0 if code == 200 else 1


if __name__ == "__main__":
    sys.exit(main())
