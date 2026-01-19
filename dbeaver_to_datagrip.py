#!/usr/bin/env python3
"""
DBeaver to DataGrip Migration Tool
Migrates PostgreSQL connections from DBeaver to DataGrip on macOS.

Usage:
    python3 dbeaver_to_datagrip.py [--dbeaver-path PATH] [--output PATH] [--dry-run]

Author: Claude
"""

import json
import xml.etree.ElementTree as ET
from xml.dom import minidom
import os
import sys
import argparse
from pathlib import Path
from datetime import datetime
import uuid
import base64
import re
from typing import Optional

# DBeaver paths on macOS
DBEAVER_PATHS = [
    Path.home() / "Library/DBeaverData/workspace6/General/.dbeaver/data-sources.json",
    Path.home() / "Library/DBeaverData/workspace6/General/.dbeaver/data-sources-local.json",
    Path.home() / ".dbeaver4/.dbeaver-data-sources.xml",  # Legacy format
    Path.home() / ".dbeaver4/General/.dbeaver/data-sources.json",
]

# DataGrip paths on macOS
DATAGRIP_BASE = Path.home() / "Library/Application Support/JetBrains"


def find_dbeaver_config() -> Optional[Path]:
    """Find the DBeaver data sources configuration file."""
    for path in DBEAVER_PATHS:
        if path.exists():
            return path
    return None


def find_datagrip_config_dir() -> Optional[Path]:
    """Find the DataGrip configuration directory."""
    if not DATAGRIP_BASE.exists():
        return None
    
    # Find the latest DataGrip version directory
    datagrip_dirs = sorted(
        [d for d in DATAGRIP_BASE.iterdir() if d.name.startswith("DataGrip")],
        reverse=True
    )
    
    if datagrip_dirs:
        return datagrip_dirs[0]
    return None


def parse_dbeaver_json(config_path: Path) -> list[dict]:
    """Parse DBeaver JSON configuration and extract PostgreSQL connections."""
    connections = []
    
    with open(config_path, 'r') as f:
        data = json.load(f)
    
    def extract_connection(conn_id: str, conn_data: dict) -> Optional[dict]:
        """Extract connection info if it's a PostgreSQL connection."""
        if not isinstance(conn_data, dict):
            return None
        
        # Check if it's a PostgreSQL connection
        provider = conn_data.get("provider", "")
        driver = conn_data.get("driver", "")
        
        if "postgres" in provider.lower() or "postgres" in driver.lower():
            config = conn_data.get("configuration", {})
            
            return {
                "id": conn_id,
                "name": conn_data.get("name", conn_id),
                "host": config.get("host", "localhost"),
                "port": config.get("port", "5432"),
                "database": config.get("database", "postgres"),
                "user": config.get("user", ""),
                "url": config.get("url", ""),
                "folder": conn_data.get("folder", ""),
                "properties": config.get("properties", {}),
                "ssh_config": conn_data.get("network-handler", {}).get("ssh_tunnel", {}),
            }
        return None
    
    def scan_for_connections(obj: dict, parent_key: str = ""):
        """Recursively scan for PostgreSQL connections in nested structure."""
        for key, value in obj.items():
            if not isinstance(value, dict):
                continue
            
            # Try to extract as a connection
            conn = extract_connection(key, value)
            if conn:
                connections.append(conn)
            else:
                # Recurse into nested dictionaries
                scan_for_connections(value, key)
    
    scan_for_connections(data)
    
    return connections


def parse_dbeaver_credentials(credentials_path: Path) -> dict:
    """Parse DBeaver credentials file if available."""
    credentials = {}
    
    if not credentials_path.exists():
        return credentials
    
    try:
        with open(credentials_path, 'r') as f:
            data = json.load(f)
        
        for conn_id, cred_data in data.items():
            if isinstance(cred_data, dict):
                credentials[conn_id] = {
                    "user": cred_data.get("#connection", {}).get("user", ""),
                    "password": cred_data.get("#connection", {}).get("password", ""),
                }
    except Exception as e:
        print(f"Warning: Could not parse credentials file: {e}")
    
    return credentials


def generate_uuid() -> str:
    """Generate a UUID for DataGrip datasource."""
    return str(uuid.uuid4())


def create_datagrip_xml(connections: list[dict], credentials: dict = None) -> str:
    """Create DataGrip data sources XML configuration."""
    
    # Root element
    root = ET.Element("project", version="4")
    
    # Component for DataSourceManager
    component = ET.SubElement(root, "component", name="DataSourceManagerImpl")
    component.set("format", "xml")
    component.set("multifile-model", "true")
    
    # Create data sources
    for conn in connections:
        conn_id = conn["id"]
        ds_uuid = generate_uuid()
        
        # Main data-source element
        ds = ET.SubElement(component, "data-source")
        ds.set("source", "LOCAL")
        ds.set("name", conn["name"])
        ds.set("uuid", ds_uuid)
        
        # Driver reference
        driver_ref = ET.SubElement(ds, "driver-ref")
        driver_ref.text = "postgresql"
        
        # Synchronize
        sync = ET.SubElement(ds, "synchronize")
        sync.text = "true"
        
        # JDBC URL
        host = conn["host"]
        port = conn["port"]
        database = conn["database"]
        jdbc_url = f"jdbc:postgresql://{host}:{port}/{database}"
        
        url_elem = ET.SubElement(ds, "jdbc-url")
        url_elem.text = jdbc_url
        
        # Working directory
        working_dir = ET.SubElement(ds, "working-dir")
        working_dir.text = "$ProjectFileDir$"
        
        # Driver properties
        driver_props = ET.SubElement(ds, "driver-properties")
        
        # Add standard PostgreSQL driver properties
        std_properties = {
            "ApplicationName": "DataGrip",
            "defaultRowFetchSize": "10000",
        }
        
        # Merge with any custom properties from DBeaver
        if conn.get("properties"):
            std_properties.update(conn["properties"])
        
        for prop_name, prop_value in std_properties.items():
            entry = ET.SubElement(driver_props, "entry")
            entry.set("key", prop_name)
            entry.set("value", str(prop_value))
        
        # Authentication
        if credentials and conn_id in credentials:
            cred = credentials[conn_id]
            if cred.get("user"):
                user_elem = ET.SubElement(ds, "user-name")
                user_elem.text = cred["user"]
        elif conn.get("user"):
            user_elem = ET.SubElement(ds, "user-name")
            user_elem.text = conn["user"]
        
        # SSH tunnel configuration if present
        if conn.get("ssh_config") and conn["ssh_config"].get("enabled"):
            ssh = conn["ssh_config"]
            ssh_config = ET.SubElement(ds, "ssh-config")
            
            if ssh.get("host"):
                ssh_host = ET.SubElement(ssh_config, "host")
                ssh_host.text = ssh["host"]
            
            if ssh.get("port"):
                ssh_port = ET.SubElement(ssh_config, "port")
                ssh_port.text = str(ssh.get("port", 22))
            
            if ssh.get("user"):
                ssh_user = ET.SubElement(ssh_config, "user")
                ssh_user.text = ssh["user"]
            
            if ssh.get("keyFile"):
                ssh_key = ET.SubElement(ssh_config, "private-key-file")
                ssh_key.text = ssh["keyFile"]
    
    # Pretty print
    xml_str = ET.tostring(root, encoding='unicode')
    dom = minidom.parseString(xml_str)
    return dom.toprettyxml(indent="  ", encoding=None)


def create_datagrip_xml_per_connection(connections: list[dict], credentials: dict = None) -> dict[str, str]:
    """Create individual DataGrip XML files for each connection (multifile format)."""
    xml_files = {}
    
    for conn in connections:
        conn_id = conn["id"]
        ds_uuid = generate_uuid()
        
        # Create safe filename
        safe_name = re.sub(r'[^\w\-]', '_', conn["name"])
        filename = f"{safe_name}.xml"
        
        # Root element
        root = ET.Element("component", name="DataSourceManagerImpl")
        root.set("format", "xml")
        
        # Main data-source element
        ds = ET.SubElement(root, "data-source")
        ds.set("source", "LOCAL")
        ds.set("name", conn["name"])
        ds.set("uuid", ds_uuid)
        
        # Driver reference
        driver_ref = ET.SubElement(ds, "driver-ref")
        driver_ref.text = "postgresql"
        
        # Synchronize
        sync = ET.SubElement(ds, "synchronize")
        sync.text = "true"
        
        # JDBC URL
        host = conn["host"]
        port = conn["port"]
        database = conn["database"]
        jdbc_url = f"jdbc:postgresql://{host}:{port}/{database}"
        
        url_elem = ET.SubElement(ds, "jdbc-url")
        url_elem.text = jdbc_url
        
        # Working directory
        working_dir = ET.SubElement(ds, "working-dir")
        working_dir.text = "$ProjectFileDir$"
        
        # Driver properties
        driver_props = ET.SubElement(ds, "driver-properties")
        
        std_properties = {
            "ApplicationName": "DataGrip",
            "defaultRowFetchSize": "10000",
        }
        
        if conn.get("properties"):
            std_properties.update(conn["properties"])
        
        for prop_name, prop_value in std_properties.items():
            entry = ET.SubElement(driver_props, "entry")
            entry.set("key", prop_name)
            entry.set("value", str(prop_value))
        
        # Authentication
        if credentials and conn_id in credentials:
            cred = credentials[conn_id]
            if cred.get("user"):
                user_elem = ET.SubElement(ds, "user-name")
                user_elem.text = cred["user"]
        elif conn.get("user"):
            user_elem = ET.SubElement(ds, "user-name")
            user_elem.text = conn["user"]
        
        # SSH tunnel configuration
        if conn.get("ssh_config") and conn["ssh_config"].get("enabled"):
            ssh = conn["ssh_config"]
            ssh_config = ET.SubElement(ds, "ssh-config")
            
            if ssh.get("host"):
                ssh_host = ET.SubElement(ssh_config, "host")
                ssh_host.text = ssh["host"]
            
            if ssh.get("port"):
                ssh_port = ET.SubElement(ssh_config, "port")
                ssh_port.text = str(ssh.get("port", 22))
            
            if ssh.get("user"):
                ssh_user = ET.SubElement(ssh_config, "user")
                ssh_user.text = ssh["user"]
            
            if ssh.get("keyFile"):
                ssh_key = ET.SubElement(ssh_config, "private-key-file")
                ssh_key.text = ssh["keyFile"]
        
        # Pretty print
        xml_str = ET.tostring(root, encoding='unicode')
        dom = minidom.parseString(xml_str)
        xml_files[filename] = dom.toprettyxml(indent="  ", encoding=None)
    
    return xml_files


def main():
    parser = argparse.ArgumentParser(
        description="Migrate DBeaver PostgreSQL connections to DataGrip",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  %(prog)s                           # Auto-detect paths and migrate
  %(prog)s --dry-run                 # Show what would be migrated
  %(prog)s --output ~/datagrip.xml   # Export to specific file
  %(prog)s --dbeaver-path ~/custom/data-sources.json
        """
    )
    
    parser.add_argument(
        "--dbeaver-path",
        type=Path,
        help="Path to DBeaver data-sources.json file"
    )
    
    parser.add_argument(
        "--credentials-path",
        type=Path,
        help="Path to DBeaver credentials-config.json file"
    )
    
    parser.add_argument(
        "--output",
        type=Path,
        help="Output path for DataGrip XML (default: ./dataSources.xml)"
    )
    
    parser.add_argument(
        "--multifile",
        action="store_true",
        help="Create separate XML files for each connection"
    )
    
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show connections that would be migrated without creating files"
    )
    
    parser.add_argument(
        "--install",
        action="store_true",
        help="Install directly to DataGrip configuration directory"
    )
    
    args = parser.parse_args()
    
    # Find DBeaver config
    if args.dbeaver_path:
        dbeaver_config = args.dbeaver_path
    else:
        dbeaver_config = find_dbeaver_config()
    
    if not dbeaver_config or not dbeaver_config.exists():
        print("Error: Could not find DBeaver configuration file.")
        print("\nSearched locations:")
        for path in DBEAVER_PATHS:
            print(f"  - {path}")
        print("\nPlease specify the path with --dbeaver-path")
        sys.exit(1)
    
    print(f"Found DBeaver config: {dbeaver_config}")
    
    # Find credentials file (usually in same directory)
    if args.credentials_path:
        credentials_path = args.credentials_path
    else:
        credentials_path = dbeaver_config.parent / "credentials-config.json"
    
    credentials = {}
    if credentials_path.exists():
        print(f"Found credentials file: {credentials_path}")
        credentials = parse_dbeaver_credentials(credentials_path)
        print("Note: DBeaver passwords are encrypted. You'll need to re-enter them in DataGrip.")
    
    # Parse connections
    try:
        connections = parse_dbeaver_json(dbeaver_config)
    except Exception as e:
        print(f"Error parsing DBeaver config: {e}")
        sys.exit(1)
    
    if not connections:
        print("No PostgreSQL connections found in DBeaver configuration.")
        sys.exit(0)
    
    print(f"\nFound {len(connections)} PostgreSQL connection(s):")
    print("-" * 60)
    
    for conn in connections:
        ssh_info = ""
        if conn.get("ssh_config") and conn["ssh_config"].get("enabled"):
            ssh = conn["ssh_config"]
            ssh_info = f" (via SSH: {ssh.get('user', '')}@{ssh.get('host', '')})"
        
        print(f"  • {conn['name']}")
        print(f"    Host: {conn['host']}:{conn['port']}")
        print(f"    Database: {conn['database']}")
        print(f"    User: {conn.get('user', 'N/A')}{ssh_info}")
        if conn.get('folder'):
            print(f"    Folder: {conn['folder']}")
        print()
    
    if args.dry_run:
        print("Dry run complete. No files created.")
        return
    
    # Determine output location
    if args.install:
        datagrip_dir = find_datagrip_config_dir()
        if not datagrip_dir:
            print("Error: Could not find DataGrip configuration directory.")
            print("Please install DataGrip or use --output to specify a custom path.")
            sys.exit(1)
        
        output_dir = datagrip_dir / "options" / "dataSources"
        output_dir.mkdir(parents=True, exist_ok=True)
        output_path = output_dir / "dataSources.xml"
        print(f"\nInstalling to DataGrip: {output_path}")
    elif args.output:
        output_path = args.output
    else:
        output_path = Path("./dataSources.xml")
    
    # Generate and save XML
    if args.multifile:
        xml_files = create_datagrip_xml_per_connection(connections, credentials)
        
        if args.install:
            for filename, xml_content in xml_files.items():
                file_path = output_dir / filename
                with open(file_path, 'w') as f:
                    f.write(xml_content)
                print(f"Created: {file_path}")
        else:
            output_dir = output_path.parent / "dataSources"
            output_dir.mkdir(parents=True, exist_ok=True)
            
            for filename, xml_content in xml_files.items():
                file_path = output_dir / filename
                with open(file_path, 'w') as f:
                    f.write(xml_content)
                print(f"Created: {file_path}")
    else:
        xml_content = create_datagrip_xml(connections, credentials)
        
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with open(output_path, 'w') as f:
            f.write(xml_content)
        
        print(f"\nCreated: {output_path}")
    
    print("\n" + "=" * 60)
    print("Migration complete!")
    print("=" * 60)
    
    if not args.install:
        print("\nTo import into DataGrip:")
        print("  1. Open DataGrip")
        print("  2. Go to File → Manage IDE Settings → Import Settings")
        print("  3. Or manually copy to:")
        print(f"     ~/Library/Application Support/JetBrains/DataGripXXXX.X/options/")
    
    print("\nNote: You will need to re-enter passwords in DataGrip")
    print("(DBeaver encrypts passwords and they cannot be directly migrated)")


if __name__ == "__main__":
    main()
