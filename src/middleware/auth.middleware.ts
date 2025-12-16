import { Request, Response, NextFunction } from "express";
import jwt from "jsonwebtoken";
import {env} from "../config/env.js"

export interface AuthenticatedRequest extends Request {
    user?: {
        userId: string;
    }
}

export const authenticate = (
    req: AuthenticatedRequest,
    res: Response,
    next: NextFunction
): void => {
    const authHeader = req.headers.authorization;

    if (!authHeader || !authHeader.startsWith('Bearer ')) {
        res.status(401).json({
            status: "error",
            message: "Auth token required (Bearer format)",
        })
        return;
    }

    const token = authHeader.split(" ")[1];

    try {
        const decoded = jwt.verify(token, env.JWT_SECRET) as unknown as {userId: string};

        req.user = {
            userId: decoded.userId,
        }

        next();
    } catch (err) {
        res.status(401).json({
            status: "error",
            message: "Invalid or expired token",
        })
    }
}