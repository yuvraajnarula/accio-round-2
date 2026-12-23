// Client-safe types shared by Genie UI components. Keep this file free of server-only imports.

export type Profile = {
  id: string;
  name?: string | null;
  email?: string | null;
  diet: string;
  allergens: string[];
  city: string;
  address: string;
  budget: number;
  is_eval?: boolean;
};

export type ToolErrorInfo = {
  code: string;
  message: string;
  hint?: string | null;
  details?: Record<string, unknown> | null;
};

export type Pricing = {
  item_total: number;
  delivery_fee: number;
  packaging_fee: number;
  taxes: number;
  total: number;
  currency: string;
  free_delivery_threshold?: number;
  note?: string;
};

export type CartItemView = {
  dish_id: string;
  name: string;
  quantity: number;
  unit_price: number;
  line_total: number;
  veg_type?: string | null;
  allergens?: string[];
  prep_minutes?: number;
  safe_for_you?: boolean;
  unsafe_reasons_human?: string[];
};

export type CartView = {
  empty: boolean;
  restaurant_id?: string | null;
  restaurant_name?: string | null;
  restaurant_is_open?: boolean | null;
  items: CartItemView[];
  item_count: number;
  pricing: Pricing;
  max_eta_minutes?: number | null;
  can_checkout: boolean;
  blockers: ToolErrorInfo[];
};

export type ToolInfo = {
  toolCallId?: string;
  toolName: string;
  state?: string;
  input?: unknown;
  output?: unknown;
  errorText?: string;
};
