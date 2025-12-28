import { Request, Response, NextFunction } from "express";
import { AuthService } from "../services/auth.service.js";

const authService = new AuthService;

export class AuthController {
    async signUp(req: Request, res: Response, next: NextFunction) {
        try {
            const result = await authService.signUp(req.body); {
                res.status(201).json({
                    status: "success",
                    data: result,
                })
            }
        } catch (err: any) {
            res.status(400).json({
                status: "error",
                message: err.message || "Sign Up failed",
            })
        }
    }

    async signIn(req: Request, res: Response, next: NextFunction) {
        try {
            const result = await authService.signIn(req.body); {
                res.status(201).json({
                    status: "success",
                    data: result,
                })
            }
        } catch (err: any) {
            res.status(400).json({
                status: "error",
                message: err.message || "Sign In failed",
            })
        }
    }

    async getMe(req: Request, res: Response, next: NextFunction) {
        try {
            const userId = (req as any).user?.userId;
            if (!userId) {
                res.status(401).json({ status: "error", message: "Unauthorized" });
                return;
            }
            const user = await authService.getMe(userId);
            res.status(200).json({
                status: "success",
                data: user,
            });
        } catch (err: any) {
            res.status(404).json({
                status: "error",
                message: err.message || "User not found",
            });
        }
    }
}