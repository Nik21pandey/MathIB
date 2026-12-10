"""
Payment Views - Cart, Orders, Payments, and Purchases
"""
from rest_framework import status
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated, AllowAny
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_exempt
from django.conf import settings
from decimal import Decimal

from .models import Cart, CartItem, Order, OrderItem, Payment, UserPurchase
from .serializers import (
    CartSerializer, CartItemSerializer,
    OrderListSerializer, OrderDetailSerializer, CreateOrderSerializer,
    PaymentSerializer, UserPurchaseSerializer
)
from .services import PaymentService
from apps.papers.models import Bundle, Paper

import logging

logger = logging.getLogger(__name__)


def _finalize_order_payment(order: Order, payment: Payment, verification: dict) -> None:
    """
    Atomically mark Payment + Order complete, provision UserPurchase entitlements,
    and clear the user's cart. Idempotent when order is already completed.
    """
    with transaction.atomic():
        if order.status != 'completed':
            payment.transaction_id = verification.get('transaction_id') or payment.transaction_id
            payment.status = 'completed'
            payment.completed_at = payment.completed_at or timezone.now()
            gateway_response_clean = {
                key: (str(value) if isinstance(value, Decimal) else value)
                for key, value in verification.items()
            }
            payment.gateway_response = gateway_response_clean
            payment.save()

            order.status = 'completed'
            order.completed_at = order.completed_at or timezone.now()
            order.save()

        for order_item in order.items.all():
            UserPurchase.objects.update_or_create(
                user=order.user,
                bundle=order_item.bundle,
                paper=order_item.paper,
                defaults={
                    'order': order,
                    'purchase_price': order_item.price,
                    'is_active': True,
                }
            )

        try:
            cart = Cart.objects.filter(user=order.user).first()
            if cart:
                cart.clear()
        except Exception as cart_err:
            logger.warning(f"Failed to clear cart for user {order.user_id}: {cart_err}")


class CartView(APIView):
    """
    GET: Get user's cart
    POST: Add item to cart
    DELETE: Clear cart
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        """Get user's shopping cart"""
        cart, created = Cart.objects.get_or_create(user=request.user)
        serializer = CartSerializer(cart)
        return Response({
            'success': True,
            'data': serializer.data
        }, status=status.HTTP_200_OK)

    def post(self, request):
        """Add item to cart"""
        cart, _ = Cart.objects.get_or_create(user=request.user)

        bundle_id = request.data.get('bundle_id')
        paper_id = request.data.get('paper_id')
        try:
            quantity = int(request.data.get('quantity', 1))
        except (TypeError, ValueError):
            return Response({
                'success': False,
                'message': 'Quantity must be a positive integer'
            }, status=status.HTTP_400_BAD_REQUEST)

        if quantity < 1:
            return Response({
                'success': False,
                'message': 'Quantity must be at least 1'
            }, status=status.HTTP_400_BAD_REQUEST)

        # Digital items are licensed 1x per student account
        digital_qty = 1

        try:
            with transaction.atomic():
                if bundle_id:
                    bundle = get_object_or_404(Bundle, id=bundle_id, is_active=True)

                    if not bundle.is_paid:
                        return Response({
                            'success': False,
                            'message': 'Cannot add free bundle to cart'
                        }, status=status.HTTP_400_BAD_REQUEST)

                    if UserPurchase.objects.filter(user=request.user, bundle=bundle, is_active=True).exists():
                        return Response({
                            'success': False,
                            'message': 'You have already purchased this bundle'
                        }, status=status.HTTP_400_BAD_REQUEST)

                    cart_item, item_created = CartItem.objects.get_or_create(
                        cart=cart,
                        bundle=bundle,
                        defaults={'price_at_addition': bundle.price, 'quantity': digital_qty}
                    )

                    if not item_created:
                        serializer = CartSerializer(cart)
                        return Response({
                            'success': True,
                            'message': 'Item is already in your cart',
                            'data': serializer.data
                        }, status=status.HTTP_200_OK)

                elif paper_id:
                    paper = get_object_or_404(Paper, id=paper_id, is_active=True)

                    if not (paper.is_premium or not paper.is_free):
                        return Response({
                            'success': False,
                            'message': 'Cannot add free paper to cart'
                        }, status=status.HTTP_400_BAD_REQUEST)

                    already_owned = UserPurchase.objects.filter(
                        user=request.user,
                        is_active=True,
                    ).filter(Q(paper=paper) | Q(bundle__papers=paper)).exists()
                    if already_owned:
                        return Response({
                            'success': False,
                            'message': 'You already own this paper'
                        }, status=status.HTTP_400_BAD_REQUEST)

                    paper_price = getattr(paper, 'price', Decimal('0.00'))

                    cart_item, item_created = CartItem.objects.get_or_create(
                        cart=cart,
                        paper=paper,
                        defaults={'price_at_addition': paper_price, 'quantity': digital_qty}
                    )

                    if not item_created:
                        serializer = CartSerializer(cart)
                        return Response({
                            'success': True,
                            'message': 'Item is already in your cart',
                            'data': serializer.data
                        }, status=status.HTTP_200_OK)

                else:
                    return Response({
                        'success': False,
                        'message': 'Must provide bundle_id or paper_id'
                    }, status=status.HTTP_400_BAD_REQUEST)

                cart.refresh_from_db()
                serializer = CartSerializer(cart)
                return Response({
                    'success': True,
                    'message': 'Item added to cart',
                    'data': serializer.data
                }, status=status.HTTP_201_CREATED)

        except Exception as e:
            logger.error(f"Error adding item to cart: {str(e)}")
            return Response({
                'success': False,
                'message': str(e)
            }, status=status.HTTP_400_BAD_REQUEST)

    def delete(self, request):
        """Clear entire cart"""
        try:
            cart = get_object_or_404(Cart, user=request.user)
            cart.clear()
            return Response({
                'success': True,
                'message': 'Cart cleared successfully'
            }, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({
                'success': False,
                'message': str(e)
            }, status=status.HTTP_400_BAD_REQUEST)


class CartItemDetailView(APIView):
    """
    PATCH: Update cart item quantity
    DELETE: Remove item from cart
    """
    permission_classes = [IsAuthenticated]

    def patch(self, request, item_id):
        """Update cart item quantity"""
        try:
            cart_item = get_object_or_404(
                CartItem,
                id=item_id,
                cart__user=request.user
            )
            
            raw_qty = request.data.get('quantity')
            if raw_qty is None:
                return Response({
                    'success': False,
                    'message': 'Quantity is required'
                }, status=status.HTTP_400_BAD_REQUEST)
            try:
                qty = int(raw_qty)
            except (TypeError, ValueError):
                return Response({
                    'success': False,
                    'message': 'Quantity must be a positive integer'
                }, status=status.HTTP_400_BAD_REQUEST)
            if qty < 1:
                return Response({
                    'success': False,
                    'message': 'Quantity must be at least 1'
                }, status=status.HTTP_400_BAD_REQUEST)

            cart_item.quantity = qty
            cart_item.save()

            serializer = CartItemSerializer(cart_item)
            return Response({
                'success': True,
                'message': 'Cart item updated',
                'data': serializer.data
            }, status=status.HTTP_200_OK)

        except Exception as e:
            return Response({
                'success': False,
                'message': str(e)
            }, status=status.HTTP_400_BAD_REQUEST)

    def delete(self, request, item_id):
        """Remove item from cart"""
        try:
            cart_item = get_object_or_404(
                CartItem,
                id=item_id,
                cart__user=request.user
            )
            cart_item.delete()
            
            return Response({
                'success': True,
                'message': 'Item removed from cart'
            }, status=status.HTTP_200_OK)

        except Exception as e:
            return Response({
                'success': False,
                'message': str(e)
            }, status=status.HTTP_400_BAD_REQUEST)


class OrderListView(APIView):
    """
    GET: List user's orders
    POST: Create order from cart
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        """Get user's order history"""
        orders = Order.objects.filter(user=request.user).prefetch_related('items')
        serializer = OrderListSerializer(orders, many=True)
        
        return Response({
            'success': True,
            'data': serializer.data,
            'count': orders.count()
        }, status=status.HTTP_200_OK)

    def post(self, request):
        """Create order from cart"""
        serializer = CreateOrderSerializer(data=request.data)
        
        if not serializer.is_valid():
            return Response({
                'success': False,
                'errors': serializer.errors
            }, status=status.HTTP_400_BAD_REQUEST)

        try:
            cart = get_object_or_404(Cart, user=request.user)
            
            if cart.items.count() == 0:
                return Response({
                    'success': False,
                    'message': 'Cart is empty'
                }, status=status.HTTP_400_BAD_REQUEST)

            with transaction.atomic():
                # Re-verify and sync cart item prices against active catalog prices to prevent price tampering
                for item in cart.items.select_related('bundle', 'paper'):
                    active_price = item.bundle.price if item.bundle else (item.paper.price if item.paper else None)
                    if active_price is not None and item.price_at_addition != active_price:
                        item.price_at_addition = active_price
                        item.save(update_fields=['price_at_addition'])

                # Calculate totals with strict 2-decimal half-up rounding (18% GST)
                from decimal import ROUND_HALF_UP
                subtotal = cart.total_amount.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
                tax = (subtotal * Decimal('0.18')).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
                discount = Decimal('0.00')
                total = (subtotal + tax - discount).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

                # Create order
                order = Order.objects.create(
                    user=request.user,
                    status='pending',
                    subtotal=subtotal,
                    tax=tax,
                    discount=discount,
                    total_amount=total,
                    currency='USD',
                    notes=serializer.validated_data.get('notes', '')
                )

                # Create order items from cart items
                for cart_item in cart.items.all():
                    OrderItem.objects.create(
                        order=order,
                        bundle=cart_item.bundle,
                        paper=cart_item.paper,
                        item_name=cart_item.bundle.name if cart_item.bundle else cart_item.paper.title,
                        price=cart_item.price_at_addition,
                        quantity=cart_item.quantity,
                        subtotal=cart_item.subtotal
                    )

                # Create payment record
                payment_method = serializer.validated_data.get('payment_method')
                payment = Payment.objects.create(
                    order=order,
                    payment_method=payment_method,
                    status='pending',
                    amount=total,
                    currency='USD'
                )

                # Initialize payment with gateway
                if payment_method == 'stripe':
                    payment_data = PaymentService.create_payment_intent_stripe(order)
                    payment.payment_intent_id = payment_data['payment_intent_id']
                    payment.save()
                    
                    response_data = {
                        'id': order.id,
                        'order_id': order.id,
                        'order_number': order.order_number,
                        'total_amount': str(total),
                        'currency': order.currency,
                        'stripe_client_secret': payment_data['client_secret'],
                        'stripe_payment_intent_id': payment_data['payment_intent_id']
                    }
                
                elif payment_method == 'razorpay':
                    # Convert USD to INR for Razorpay with configurable rate and strict rounding
                    from decimal import ROUND_HALF_UP
                    USD_TO_INR_RATE = getattr(settings, 'USD_TO_INR_RATE', Decimal('83.50'))
                    total_inr = (total * USD_TO_INR_RATE).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
                    
                    # Create a temporary order copy with INR for Razorpay
                    order.currency = 'INR'
                    order.total_amount = total_inr
                    order.save()
                    
                    payment_data = PaymentService.create_payment_intent_razorpay(order)
                    payment.payment_intent_id = payment_data['order_id']
                    payment.currency = 'INR'
                    payment.amount = total_inr
                    payment.save()
                    
                    response_data = {
                        'id': order.id,
                        'order_id': order.id,
                        'order_number': order.order_number,
                        'total_amount': str(total),
                        'total_amount_inr': str(total_inr),
                        'currency': 'USD',
                        'payment_currency': 'INR',
                        'conversion_rate': str(USD_TO_INR_RATE),
                        'razorpay_order_id': payment_data['order_id'],
                        'razorpay_key_id': payment_data['key_id']
                    }
                
                else:
                    response_data = {
                        'id': order.id,
                        'order_id': order.id,
                        'order_number': order.order_number,
                        'total_amount': str(total),
                        'currency': order.currency
                    }

                return Response({
                    'success': True,
                    'message': 'Order created successfully',
                    'data': response_data
                }, status=status.HTTP_201_CREATED)

        except Exception as e:
            logger.error(f"Error creating order: {str(e)}")
            return Response({
                'success': False,
                'message': f'Failed to create order: {str(e)}'
            }, status=status.HTTP_400_BAD_REQUEST)


class OrderDetailView(APIView):
    """
    GET: Get order details
    PATCH: Cancel order (if pending)
    """
    permission_classes = [IsAuthenticated]

    def get(self, request, order_id):
        """Get order details"""
        order = get_object_or_404(
            Order,
            id=order_id,
            user=request.user
        )
        serializer = OrderDetailSerializer(order)
        
        return Response({
            'success': True,
            'data': serializer.data
        }, status=status.HTTP_200_OK)

    def patch(self, request, order_id):
        """Cancel order if pending"""
        order = get_object_or_404(
            Order,
            id=order_id,
            user=request.user
        )

        if order.status != 'pending':
            return Response({
                'success': False,
                'message': 'Only pending orders can be cancelled'
            }, status=status.HTTP_400_BAD_REQUEST)

        order.status = 'cancelled'
        order.save()

        if hasattr(order, 'payment'):
            order.payment.status = 'cancelled'
            order.payment.save()

        return Response({
            'success': True,
            'message': 'Order cancelled successfully'
        }, status=status.HTTP_200_OK)


class ConfirmPaymentView(APIView):
    """
    POST: Confirm payment completion
    """
    permission_classes = [IsAuthenticated]

    def post(self, request):
        """Confirm payment after gateway confirmation"""
        order_id = request.data.get('order_id')
        payment_method = request.data.get('payment_method')

        try:
            order = get_object_or_404(
                Order,
                id=order_id,
                user=request.user
            )
            
            payment = get_object_or_404(Payment, order=order)

            # Idempotency check: if already completed, return existing confirmation
            if order.status == 'completed':
                return Response({
                    'success': True,
                    'message': 'Payment already confirmed',
                    'data': {
                        'order_id': order.id,
                        'order_number': order.order_number,
                        'amount': float(payment.amount),
                        'status': payment.status
                    }
                }, status=status.HTTP_200_OK)

            if order.status in ('cancelled', 'refunded'):
                return Response({
                    'success': False,
                    'message': f'Cannot confirm payment for a {order.status} order'
                }, status=status.HTTP_400_BAD_REQUEST)

            if payment_method != payment.payment_method:
                return Response({
                    'success': False,
                    'message': 'Payment method does not match order payment record'
                }, status=status.HTTP_400_BAD_REQUEST)

            # Verify with payment gateway
            if payment_method == 'stripe':
                stripe_payment_intent_id = request.data.get('stripe_payment_intent_id')
                if not stripe_payment_intent_id:
                    return Response({
                        'success': False,
                        'message': 'Missing stripe_payment_intent_id'
                    }, status=status.HTTP_400_BAD_REQUEST)
                if payment.payment_intent_id and stripe_payment_intent_id != payment.payment_intent_id:
                    return Response({
                        'success': False,
                        'message': 'Stripe PaymentIntent ID mismatch'
                    }, status=status.HTTP_400_BAD_REQUEST)
                verification = PaymentService.verify_stripe_payment(stripe_payment_intent_id)

            elif payment_method == 'razorpay':
                razorpay_payment_id = request.data.get('razorpay_payment_id')
                razorpay_order_id = request.data.get('razorpay_order_id')
                razorpay_signature = request.data.get('razorpay_signature')
                if not all([razorpay_payment_id, razorpay_order_id, razorpay_signature]):
                    return Response({
                        'success': False,
                        'message': 'Missing Razorpay payment confirmation fields'
                    }, status=status.HTTP_400_BAD_REQUEST)
                if payment.payment_intent_id and razorpay_order_id != payment.payment_intent_id:
                    return Response({
                        'success': False,
                        'message': 'Razorpay order ID mismatch'
                    }, status=status.HTTP_400_BAD_REQUEST)

                verification = PaymentService.verify_razorpay_payment(
                    razorpay_payment_id,
                    razorpay_order_id,
                    razorpay_signature
                )
            else:
                return Response({
                    'success': False,
                    'message': 'Invalid payment method'
                }, status=status.HTTP_400_BAD_REQUEST)

            if verification.get('success'):
                verified_currency = verification.get('currency')
                if verified_currency and str(verified_currency).upper() != payment.currency.upper():
                    payment.mark_failed(
                        f"Currency mismatch: expected {payment.currency}, got {verified_currency}"
                    )
                    return Response({
                        'success': False,
                        'message': 'Payment currency mismatch'
                    }, status=status.HTTP_400_BAD_REQUEST)

                verified_amount = verification.get('amount')
                if verified_amount is not None:
                    try:
                        verified_decimal = Decimal(str(verified_amount))
                    except Exception:
                        verified_decimal = Decimal('0.00')
                    if verified_decimal < (payment.amount - Decimal('0.01')):
                        payment.mark_failed(
                            f"Amount mismatch: expected {payment.amount}, got {verified_decimal}"
                        )
                        return Response({
                            'success': False,
                            'message': 'Verified payment amount is less than order total'
                        }, status=status.HTTP_400_BAD_REQUEST)

                _finalize_order_payment(order, payment, verification)

                return Response({
                    'success': True,
                    'message': 'Payment confirmed successfully',
                    'data': {
                        'order_id': order.id,
                        'order_number': order.order_number,
                        'amount': float(payment.amount),
                        'status': payment.status
                    }
                }, status=status.HTTP_200_OK)
            else:
                payment.mark_failed(verification.get('error', 'Payment verification failed'))
                return Response({
                    'success': False,
                    'message': verification.get('error', 'Payment verification failed')
                }, status=status.HTTP_400_BAD_REQUEST)

        except Exception as e:
            logger.error(f"Error confirming payment: {str(e)}")
            return Response({
                'success': False,
                'message': str(e)
            }, status=status.HTTP_400_BAD_REQUEST)


class UserPurchasesView(APIView):
    """
    GET: List user's purchases
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        """Get user's purchase history"""
        purchases = UserPurchase.objects.filter(
            user=request.user,
            is_active=True
        ).select_related('bundle', 'paper', 'order')

        serializer = UserPurchaseSerializer(purchases, many=True)
        
        return Response({
            'success': True,
            'data': serializer.data,
            'count': purchases.count()
        }, status=status.HTTP_200_OK)


class CheckPurchaseView(APIView):
    """
    GET: Check if user has purchased a specific item (direct or via bundle)
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        """Check purchase status"""
        bundle_id = request.query_params.get('bundle_id')
        paper_id = request.query_params.get('paper_id')

        try:
            if bundle_id:
                purchase = UserPurchase.objects.filter(
                    user=request.user,
                    bundle_id=bundle_id,
                    is_active=True
                ).first()
            elif paper_id:
                purchase = UserPurchase.objects.filter(
                    user=request.user,
                    is_active=True
                ).filter(Q(paper_id=paper_id) | Q(bundle__papers__id=paper_id)).distinct().first()
            else:
                return Response({
                    'success': False,
                    'message': 'Must provide bundle_id or paper_id'
                }, status=status.HTTP_400_BAD_REQUEST)

            if purchase and purchase.has_access():
                return Response({
                    'success': True,
                    'has_purchased': True,
                    'purchase_date': purchase.purchased_at
                }, status=status.HTTP_200_OK)
            else:
                return Response({
                    'success': True,
                    'has_purchased': False
                }, status=status.HTTP_200_OK)

        except Exception as e:
            return Response({
                'success': False,
                'message': str(e)
            }, status=status.HTTP_400_BAD_REQUEST)


@method_decorator(csrf_exempt, name='dispatch')
class StripeWebhookView(APIView):
    """
    POST: Asynchronous Stripe webhook handler for payment_intent events.
    """
    permission_classes = [AllowAny]

    def post(self, request):
        sig_header = request.META.get('HTTP_STRIPE_SIGNATURE', '')
        result = PaymentService.process_webhook_stripe(request.body, sig_header)
        intent_id = result.get('payment_intent_id')
        event_type = result.get('event_type')

        if event_type == 'payment_succeeded' and intent_id:
            payment = Payment.objects.select_related('order', 'order__user').filter(
                payment_intent_id=intent_id,
                payment_method='stripe',
            ).first()
            if payment:
                _finalize_order_payment(payment.order, payment, {
                    'transaction_id': intent_id,
                    'event_type': event_type,
                    'metadata': result.get('metadata', {}),
                })
            return Response({'received': True}, status=status.HTTP_200_OK)

        if event_type == 'payment_failed' and intent_id:
            payment = Payment.objects.filter(payment_intent_id=intent_id, payment_method='stripe').first()
            if payment and payment.status != 'completed':
                payment.mark_failed(result.get('error', 'Stripe payment failed'))
            return Response({'received': True}, status=status.HTTP_200_OK)

        if not result.get('success', False):
            return Response(
                {'success': False, 'message': result.get('error', 'Invalid webhook')},
                status=status.HTTP_400_BAD_REQUEST,
            )

        return Response({'received': True}, status=status.HTTP_200_OK)


@method_decorator(csrf_exempt, name='dispatch')
class RazorpayWebhookView(APIView):
    """
    POST: Asynchronous Razorpay webhook handler (HMAC-SHA256 verified).
    """
    permission_classes = [AllowAny]

    def post(self, request):
        sig_header = request.META.get('HTTP_X_RAZORPAY_SIGNATURE', '')
        result = PaymentService.process_webhook_razorpay(request.body, sig_header)
        if not result.get('success'):
            return Response(
                {'success': False, 'message': result.get('error', 'Invalid signature')},
                status=status.HTTP_400_BAD_REQUEST,
            )

        event_type = result.get('event_type', '')
        razorpay_order_id = result.get('razorpay_order_id')

        if razorpay_order_id and event_type in ('payment.captured', 'order.paid'):
            payment = Payment.objects.select_related('order', 'order__user').filter(
                payment_intent_id=razorpay_order_id,
                payment_method='razorpay',
            ).first()
            if payment:
                amt = result.get('amount')
                curr = result.get('currency', payment.currency)
                if amt is not None and amt < (payment.amount - Decimal('0.01')):
                    return Response({'success': False, 'message': 'Amount mismatch'}, status=status.HTTP_400_BAD_REQUEST)
                if curr.upper() != payment.currency.upper():
                    return Response({'success': False, 'message': 'Currency mismatch'}, status=status.HTTP_400_BAD_REQUEST)
                _finalize_order_payment(payment.order, payment, result)

        elif razorpay_order_id and event_type == 'payment.failed':
            payment = Payment.objects.filter(
                payment_intent_id=razorpay_order_id,
                payment_method='razorpay',
            ).first()
            if payment and payment.status != 'completed':
                payment.mark_failed('Razorpay payment failed via webhook')

        return Response({'received': True}, status=status.HTTP_200_OK)
