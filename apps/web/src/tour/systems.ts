/** The ways in, as INTEGRATION.md describes them. */
export type System = {
  name: string;
  way: string; // one line for somebody who chooses
  program?: { name: string; user: string; environment: string; factory: string };
};

export const SYSTEMS: Record<string, System> = {
  odoo: {
    name: "Odoo 18",
    way: "A connector reads every 15 minutes, and writes approved plans later if you want",
    program: {
      name: "Odoo connector",
      user: "In Odoo, make a user for TRACER that may read sales, purchases, inventory and manufacturing. Under Preferences, Account Security, give it an API key.",
      environment: "ODOO_URL=https://odoo.example.com\nODOO_DATABASE=...\nODOO_LOGIN=...\nODOO_API_KEY=...",
      factory: "tracer.entrypoints.odoo.app:create_connector",
    },
  },
  erpnext: {
    name: "ERPNext 15",
    way: "A connector reads every 15 minutes, and writes approved plans later if you want",
    program: {
      name: "ERPNext connector",
      user: "In ERPNext, make a user for TRACER that may read selling, buying, stock and manufacturing. Under Settings, API Access, generate its keys.",
      environment: "ERPNEXT_URL=https://erp.example.com\nERPNEXT_COMPANY=...\nERPNEXT_KEY=...\nERPNEXT_SECRET=...",
      factory: "tracer.entrypoints.erpnext.app:create_connector",
    },
  },
  lists: {
    name: "SAP, Dynamics, Oracle, NetSuite, Tally, Excel",
    way: "You bring lists as your system exports them, and confirm once what each column is",
  },
  program: {
    name: "Your own middleware",
    way: "You send one JSON format, and answer three calls when plans are to be carried out",
  },
};
