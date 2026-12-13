import axios from 'axios';

const API_BASE = '/api';

export interface PriceHistoryPoint {
    date: string;
    price: number;
}

export interface ProductPriceHistory {
    shop_name: string;
    history: PriceHistoryPoint[];
}

export interface ValuationHistoryPoint {
    period_label: string;
    date: string;
    weighted_price: number;
    buy_guide_p25: number;
    min_price: number;
    max_price: number;
    samples_count: number;
    is_quarterly_snapshot: boolean;
    is_carried_forward?: boolean;
}

export interface ProductValuationHistory {
    product_id: number;
    product_name: string;
    sub_category?: string | null;
    is_vintage: boolean;
    launch_msrp: number;
    current_weighted_price: number;
    recommended_buy_price: number;
    fair_ceiling_price: number;
    appreciation_vs_msrp_eur: number;
    appreciation_vs_msrp_pct: number;
    quarterly_change_pct: number;
    active_offers_count: number;
    historical_quarters_count: number;
    valuation_source: string;
    confidence_label: string;
    series: ValuationHistoryPoint[];
}

export const getProductPriceHistory = async (productId: number): Promise<ProductPriceHistory[]> => {
    const response = await axios.get(`${API_BASE}/products/${productId}/price-history`);
    return response.data;
};

export const getProductValuationHistory = async (productId: number): Promise<ProductValuationHistory> => {
    const response = await axios.get(`${API_BASE}/products/${productId}/valuation-history`);
    return response.data;
};

export const getUniqueShops = async (): Promise<string[]> => {
    const response = await axios.get(`${API_BASE}/products/shops`);
    return response.data;
};

export const refreshProductImage = async (identifier: string | number): Promise<any> => {
    const response = await axios.post(`${API_BASE}/products/${identifier}/refresh-image`);
    return response.data;
};
