// eslint-disable-next-line @typescript-eslint/no-explicit-any
export interface ApiResponse<T = any> {
  status: "success" | "error";
  message?: string;
  data?: T;
  errors?: Array<{ field: string; message: string }>;
}

export const apiClient = {
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  async request<T = any>(
    endpoint: string,
    options: RequestInit = {},
  ): Promise<ApiResponse<T>> {
    const token = localStorage.getItem("token");

    const headers: Record<string, string> = {
      ...(options.headers as Record<string, string>),
    };

    if (
      !(options.body instanceof FormData) &&
      !(options.body instanceof Blob) &&
      !(options.body instanceof ArrayBuffer) &&
      !headers["Content-Type"]
    ) {
      headers["Content-Type"] = "application/json";
    }

    if (token) {
      headers["Authorization"] = `Bearer ${token}`;
    }

    try {
      const response = await fetch(`/api${endpoint}`, {
        ...options,
        headers,
      });

      const data = await response.json();

      if (!response.ok) {
        throw new Error(data.message || "request failed");
      }

      return data;
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
    } catch (err: any) {
      throw new Error(err.message || "Network error occured", { cause: err });
    }
  },

  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  get<T = any>(endpoint: string) {
    return this.request<T>(endpoint, { method: "GET" });
  },

  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  post<T = any>(endpoint: string, body: any) {
    return this.request<T>(endpoint, {
      method: "POST",
      body: JSON.stringify(body),
    });
  },

  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  put<T = any>(endpoint: string, body: any, options: RequestInit = {}) {
    return this.request<T>(endpoint, {
      method: "PUT",
      body,
      ...options,
    });
  },

  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  delete<T = any>(endpoint: string) {
    return this.request<T>(endpoint, { method: "DELETE" });
  },
};
