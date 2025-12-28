import type { SignUp, SignIn } from "../schemas/auth.schema.js";
import bcrypt from 'bcrypt';
import jwt from 'jsonwebtoken'
import { env } from '../config/env.js'
import {prisma } from "../config/db.js"

const SALT = 12;

export class AuthService {
    async signUp(input: SignUp) {
        const userExists = await prisma.user.findFirst({
            where: {
                OR: [{email: input.email}, {username: input.username}],
            },
        });

        if (userExists) {
            const field = userExists.email === input.email ? "email" : "username";
            throw new Error(`${field} is already in use`);
        }

        const passwordHash = await bcrypt.hash(input.password, SALT);

        const user = await prisma.user.create({
            data: {
                email: input.email,
                username: input.username,
                password: passwordHash,
            },
            select: {
                id: true,
                email: true,
                username: true,
                createdAt: true,
            },
        });

        const token = this.generateToken(user.id);

        return {user, token};
    }

    async signIn(input: SignIn) {
        const user = await prisma.user.findUnique({
            where: { email: input.email }
        })

        if (!user) {
            throw new Error("Email doesn't exist!")
        }

        const isPasswordValid = await bcrypt.compare(input.password, user.password);
        if (!isPasswordValid) {
            throw new Error('Invalid email or password');
        }

        const token = this.generateToken(user.id);

        return {
            user: {
                id: user.id,
                email: user.email,
                username: user.username,
                createdAt: user.createdAt,
            },
            token
        }
    }

    async getMe(userId: string) {
        const user = await prisma.user.findUnique({
            where: { id: userId },
            select: {
                id: true,
                email: true,
                username: true,
                createdAt: true,
            },
        });

        if (!user) {
            throw new Error("User not found");
        }

        return user;
    }

    private generateToken(userId: string): string {
        return jwt.sign({userId}, env.JWT_SECRET, {
            expiresIn: env.JWT_EXPIRES_IN as any
        })
    }
}

